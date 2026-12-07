"""Resume a measured-coordinate Ibex floorplan through the native ORFS finish targets."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time

from paired_ibex import design_conditions
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_evidence import inspect, verify_final_gds, verify_guides, verify_routed_database
from m02_ibex_synthesis_from_export import experiment_identity, verify_backend_views


PHYSICAL_STAGES = (('place','3_place.odb'), ('cts','4_cts.odb'), ('grt','5_1_grt.odb'),
                   ('route','5_route.odb'), ('finish','6_final.gds'))


def save(path, value):
    pending = path.with_suffix('.pending')
    pending.write_text(json.dumps(value,indent=2)+'\n')
    pending.replace(path)


def cts_tree_readback(log):
    """Collect only records emitted by CTS, including partial runs."""
    records = []
    current = None
    with log.open(errors='replace') as stream:
        for line in stream:
            line = line.strip()
            if line == 'clock_tree_synthesis' or line.startswith('clock_tree_synthesis '):
                current = dict(command=line, clustering=[], networks=[])
                records.append(current)
                continue
            if current is None or not line.startswith('[INFO CTS-'):
                continue
            cluster = re.fullmatch(
                r'\[INFO CTS-0204\] A clustering solution was found from clustering size of (\d+) '
                r'and (?:max )?clustering diameter of (\d+(?:\.\d+)?)\.', line)
            if buffer := re.fullmatch(r'\[INFO CTS-0049\] Characterization buffer is (\S+)\.', line):
                current['characterizationBuffer'] = buffer[1]
            elif sinks := re.fullmatch(r'\[INFO CTS-0010\] +Clock net "(.+)" has (\d+) sinks\.', line):
                current.setdefault('inputClockNets', []).append(dict(name=sinks[1], sinks=int(sinks[2])))
            elif cluster:
                current['clustering'].append(dict(size=int(cluster[1]), diameterUm=float(cluster[2])))
            elif net := re.fullmatch(r'\[INFO CTS-0098\] Clock net "(.+)"', line):
                current['networks'].append(dict(name=net[1]))
            elif count := re.fullmatch(r'\[INFO CTS-0037\] Total number of delay buffers: (\d+)', line):
                current['delayBuffers'] = int(count[1])
            elif current['networks']:
                network = current['networks'][-1]
                if sinks := re.fullmatch(r'\[INFO CTS-0099\] +Sinks (\d+)', line):
                    network['sinks'] = int(sinks[1])
                elif depth := re.fullmatch(r'\[INFO CTS-0102\] +Path depth (\d+) - (\d+)', line):
                    network['depthRange'] = [int(depth[1]), int(depth[2])]
    return records


def checked(binding):
    path = Path(binding['path'])
    if ref(path) != binding:
        raise ValueError('Input changed: '+str(path))
    return path


def child_cpu_ticks(pid):
    """Track CPU consumed by the command and its descendants on the Linux runner."""
    pending=[pid]
    ticks=0
    while pending:
        child=pending.pop()
        task=Path('/proc')/str(child)
        try:
            fields=(task/'stat').read_text().rsplit(')',1)[1].split()
            if int(fields[2])!=pid:
                continue
            ticks+=sum(int(value) for value in fields[11:15])
            pending.extend(map(int,(task/'task'/str(child)/'children').read_text().split()))
        except (FileNotFoundError,ProcessLookupError):
            continue
    return ticks


def run_stage(command, env, log, timeout, *, idle_timeout=None, pass_fds=()):
    with log.open('x') as output:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT,
                                   env=env, start_new_session=True, pass_fds=pass_fds)
        try:
            if idle_timeout is None:
                code = process.wait(timeout=timeout)
            else:
                start = updated = time.monotonic()
                size = 0
                cpu = child_cpu_ticks(process.pid)
                while True:
                    now = time.monotonic()
                    remaining = min(start+timeout-now, updated+idle_timeout-now)
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout if now>=start+timeout else idle_timeout)
                    try:
                        code = process.wait(timeout=min(remaining,idle_timeout/3,15))
                        break
                    except subprocess.TimeoutExpired:
                        current = log.stat().st_size
                        elapsed_cpu = child_cpu_ticks(process.pid)
                        if current != size or elapsed_cpu > cpu:
                            size = current
                            updated = time.monotonic()
                        cpu = elapsed_cpu
            if code:
                raise subprocess.CalledProcessError(code, command)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            raise


def sampled_pair_request(baseline, design, point_id, seed):
    from m02_architecture_doe import create_design
    if type(seed) is not int:
        raise ValueError('Expected an integer physical seed')
    plan = read(checked(design))
    seeds = [pair['seed'] for pair in plan['pairs'] if pair['pointId']==point_id]
    canonical = create_design(plan['designSeed'],seeds)
    if seed not in seeds or any(plan[key]!=value for key,value in canonical.items()):
        raise ValueError('Point or seed differs from the frozen DOE')
    point, = [p for p in canonical['points'] if p['pointId']==point_id]
    return dict(read(checked(baseline)), seed=seed, planSha256=design['sha256']), point


def write_sample_requests(design_path, point_id, parent):
    design=ref(design_path.resolve(strict=True))
    plan=read(design_path)
    baseline=Path(__file__).resolve().parents[2]/'evidence/acg-m02-paired-real-run-v1/meta/reference-request.json'
    reference=ref(baseline)
    seeds=[item['seed'] for item in plan['pairs'] if item['pointId']==point_id]
    if len(seeds)!=3:
        raise ValueError('Expected three assigned seeds')
    rows=[]
    for seed in seeds:
        request,point=sampled_pair_request(reference,design,point_id,seed)
        folder=parent/f'seed-{seed}'
        folder.mkdir(parents=True,exist_ok=True)
        target=folder/'reference-request.json'
        payload=(json.dumps(request,indent=2)+'\n').encode()
        with tempfile.NamedTemporaryFile(dir=folder) as stage:
            stage.write(payload)
            stage.flush()
            try:
                os.link(stage.name,target)
            except FileExistsError:
                if target.read_bytes()!=payload:
                    raise ValueError('Existing official request differs from the experiment')
        rows.append(dict(design=design,point=point,seed=seed,reference=ref(target)))
    return rows


def paired_settings(inputs, sample=None):
    control = Path(__file__).resolve().parents[2]/'evidence/acg-m02-paired-real-run-v1'
    branch = read(control/'receipt.json')['branches']['reference']
    request = control/'meta/reference-request.json'
    if ref(request)['sha256'] != branch['request']['sha256']:
        raise ValueError('Official reference request changed')
    baseline = read(request)
    expected_conditions = read(control/'native-finish-check/official-placement-config-replay.json')['conditions']
    resolved = inputs['resolved']
    if inputs['conditions'] != expected_conditions or design_conditions(resolved) != expected_conditions:
        raise ValueError('RTL or placement conditions differ from official reference')
    constraints = resolved['SDC_FILE']
    if len(constraints) != 1 or ref(Path(constraints[0]))['sha256'] != baseline['renderedSdc']['sha256']:
        raise ValueError('Clock constraint differs from official reference')
    if sample is not None:
        expected,point=sampled_pair_request(ref(request),sample['design'],sample['point']['pointId'],sample['seed'])
        if (point!=sample['point'] or point['pointId']!=inputs.get('pointId') or point['variables']!=inputs.get('variables')
                or read(checked(sample['reference']))!=expected):
            raise ValueError('Reference request does not match the selected sample')
        request=checked(sample['reference'])
        baseline=expected
    elif inputs.get('pointId'):
        raise ValueError('A sampled Ibex placement requires its assigned DOE seed')
    settings = {k:str(baseline['seed']) for k in ('GPL_RANDOM_SEED','GRT_SEED','OR_SEED')}
    hooks = {}
    for key,name in [('PRE_FINAL_REPORT_TCL','activity-hook.tcl'),('POST_FINAL_REPORT_TCL','report-hook.tcl')]:
        binding = branch['artifacts'][name]
        path = Path(binding['sourcePath'])
        hooks[key] = ref(path)
        if hooks[key]['sha256'] != binding['sha256']:
            raise ValueError('Official reporting hook changed: '+name)
        settings[key] = str(path)
    return settings,dict(reference=ref(request),conditions=inputs['conditions'],seed=baseline['seed'],
                         activity=baseline['activity'],hooks=hooks,**({'sample':sample} if sample else {}))


def verify_placement_constraints(directory, binding, *, require_final=False, require_placed=False):
    paths = [directory/'2_1_floorplan.sdc']
    final = directory/'2_floorplan.sdc'
    if require_final or final.exists():
        paths.append(final)
    placed = directory/'3_place.sdc'
    if require_placed or placed.exists():
        paths.append(placed)
    for path in paths:
        if not path.is_file() or ref(path)['sha256'] != binding['sha256']:
            raise ValueError('Placement timing constraints differ: '+str(path))


def placement_workspace(source, target, variant, db):
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
            stage = Path(temporary)/'work'
            for category in ('results','logs','objects','reports'):
                original = source/category/variant
                directory = stage/category/variant
                directory.mkdir(parents=True)
                for path in original.iterdir():
                    if path.is_file() and (path.name.startswith(('1_','2_')) or
                            path.name in ('mem.json','clock_period.txt','abc.constr','copyright.txt','synth_check.txt','synth_stat.txt')):
                        shutil.copy2(path,directory/path.name)
            stage.rename(target)
    if ref(target/'results'/variant/db.name)['sha256'] != ref(db)['sha256']:
        raise ValueError('Copied floorplan differs')


def pin_access_classes(checkpoint, executable, expected, log):
    database = checked(read(checkpoint)['output'])
    script = Path(__file__).with_name('m02_pin_access_classes.tcl').resolve()
    with log.open('w') as output:
        subprocess.run([executable, '-no_init', '-threads', '1', '-exit', str(script)], check=True,
                       stdout=output, stderr=subprocess.STDOUT, timeout=60,
                       env=dict(os.environ, M02_CTS=str(database)))
    cells = {}
    for line in log.read_text().splitlines():
        if line.startswith('M02_PA_CLASS '):
            _, master, instances, classes, x, y, orientations = line.split()
            if master in cells:
                raise ValueError('Duplicate pin-access master')
            cells[master] = dict(instances=int(instances), classes=int(classes), xAndOrientation=int(x),
                                 yAndOrientation=int(y), orientations=int(orientations))
    if not cells or sum(row['classes'] for row in cells.values()) != expected:
        raise ValueError('CTS pin-access classes differ from the native routing count')
    return dict(checkpoint=ref(checkpoint), executable=ref(Path(executable)), script=ref(script),
                log=ref(log), verifiedClasses=expected, byMaster=cells)


def record_pin_access_classes(failure, stage, progress, checkpoint, command, log):
    if (stage != 'grt' or not progress.get('pinAccessStarted') or progress['pinAccessComplete']
            or 'uniqueInstances' not in progress):
        return
    try:
        executable, = [arg.split('=',1)[1] for arg in command if arg.startswith('OPENROAD_EXE=')]
        failure['pinAccessClasses'] = pin_access_classes(
            checkpoint,executable,progress['uniqueInstances'],log.with_suffix('.classes.log'))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        failure['pinAccessDiagnosticError'] = str(error)


class PhysicalOutputRejected(ValueError):
    """The physical stage ran but its measured output failed verification."""


def verify_stage_output(target, path, base, out):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('Missing or empty physical result: '+str(path))
    if target == 'cts':
        from m02_finish_replayed_pair import verify_cts_constraints
        verify_cts_constraints(path.with_name('3_place.sdc'),path.with_name('4_cts.sdc'))
    if target in ('place', 'cts'):
        executable, = [arg.split('=', 1)[1] for arg in base if arg.startswith('OPENROAD_EXE=')]
        script = Path(__file__).with_name('m02_check_placed_database.tcl')
        result = subprocess.run([executable, '-exit', str(script)], capture_output=True,
                                text=True, timeout=120, env=dict(os.environ, M02_PLACED_DATABASE=str(path)))
        records = [line.split() for line in result.stdout.splitlines() if line.startswith('M02_PLACEMENT_OK ')]
        if result.returncode or len(records) != 1:
            raise ValueError(f'{target} placement check failed: '+(result.stdout+result.stderr)[-1500:])
        _, design, rows, instances = records[0]
        save(out/(target+'-placement-readback.json'), dict(database=ref(path), checker=ref(script),
             executable=ref(Path(executable)), design=design, rows=int(rows), instances=int(instances)))
    if target == 'grt':
        executable, = [v.split('=',1)[1] for v in base if v.startswith('OPENROAD_EXE=')]
        guides = verify_guides(path,path.with_name('route.guide'),executable)
        save(out/'route-guide-readback.json',dict(database=ref(path),**guides))
    if target == 'route':
        executable, = [v.split('=',1)[1] for v in base if v.startswith('OPENROAD_EXE=')]
        connectivity = verify_routed_database(path, executable)
        save(out/'route-connectivity.json',dict(database=ref(path),**connectivity))


def finish(layout, out, timeout, through_resize=False, sample=None):
    floorplan = read(layout/'floorplan.json')
    if not sample and floorplan['coordinate'] not in ('h7-v095','h7-v105','h9-v095','h9-v105'):
        raise ValueError('Expected a measured M02 coordinate')
    synthesis = checked(floorplan['source'])
    data = read(synthesis)
    inputs = read(checked(data['inputs']))
    library = checked(inputs['receipt']).parent
    identity=experiment_identity(read(library/'receipt.json'))
    if any(floorplan.get(k)!=v for k,v in identity.items()):
        raise ValueError('Floorplan experiment differs from the selected library')
    _, site, views = verify_backend_views(library, inputs, physical=True)
    db = checked(floorplan['database'])
    pdn = checked(floorplan['pdn'])
    checked(floorplan['referencePdn'])
    base = [*inputs['command'][:-1], 'PDN_TCL='+str(pdn), 'TAPCELL_TCL=']
    if (floorplan['coordinate'] != inputs['coordinate'] or site != floorplan['site']
            or inputs['views'] != {k:ref(v) for k,v in views.items()}
            or floorplan['command'] != [*base,str(db)]):
        raise ValueError('Floorplan inputs differ from verified synthesis')
    work = synthesis.parent/'work'
    variant = db.parent.relative_to(work/'results')
    out.mkdir(parents=True,exist_ok=True)
    env = dict(os.environ,PATH=str(synthesis.parent/'locked-bin')+os.pathsep+os.environ['PATH'])
    with (out/'physical.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        settings, pair = paired_settings(inputs,sample)
        pair_file=out/'pair-settings.json'
        if pair_file.exists() and read(pair_file)!=dict(pair,resolved=settings):
            raise ValueError('Physical directory belongs to a different experiment or seed')
        if sample and not pair_file.exists():
            if (out/'work').exists():
                raise ValueError('Existing sampled work has no seed binding')
            save(pair_file,dict(pair,resolved=settings))
        source_work = work
        work = out/'work'
        placement_workspace(source_work,work,variant,db)
        source_sdc = ref(db.with_name('2_1_floorplan.sdc'))
        if floorplan.get('constraints', source_sdc) != source_sdc:
            raise ValueError('Floorplan timing constraints changed')
        verify_placement_constraints(work/'results'/variant, source_sdc)
        base = [v for v in base if not v.startswith('WORK_HOME=')]
        base += ['WORK_HOME='+str(work),*(k+'='+v for k,v in settings.items())]
        capture = out/'capture-settings.mk'
        capture.write_text(''.join('$(info M02_PAIR_'+k+'=$('+k+'))\n' for k in settings)+'.PHONY: m02-pair-settings\nm02-pair-settings:\n\t@true\n')
        captured = subprocess.run([*base,'-f',str(capture),'m02-pair-settings'],check=True,capture_output=True,text=True,env=env,timeout=30)
        resolved = dict(line[9:].split('=',1) for line in captured.stdout.splitlines() if line.startswith('M02_PAIR_'))
        if resolved != settings:
            raise ValueError('ORFS resolved different seeds or final reporting hooks')
        save(out/'pair-settings.json',dict(pair,resolved=resolved))
        stages = [('resize','3_4_place_resized.odb')] if through_resize else PHYSICAL_STAGES
        for target,product in stages:
            receipt = out/(target+'.json')
            command = [*base,str(work/'results'/variant/product) if through_resize else target]
            if target == 'finish':
                from m02_finish_replayed_pair import research_stream_options
                previous_cmd = read(receipt)['command'] if receipt.exists() else None
                command = [*base,*research_stream_options(base,out,previous_cmd),target]
            evidence = dict(source=ref(layout/'floorplan.json'),**identity,command=command)
            path = work/'results'/variant/product
            reused = receipt.exists()
            if reused:
                if read(receipt) != dict(evidence,output=ref(path)):
                    raise ValueError('Recorded physical stage differs: '+target)
            else:
                log = next(out/f'{target}-{n}.log' for n in range(1,10000) if not (out/f'{target}-{n}.log').exists())
                try:
                    routing = target in ('grt','route')
                    stage_env = env
                    if target == 'cts':
                        stage_env = env.copy()
                        stage_env.setdefault('PRE_CTS_TCL', str(Path(__file__).with_name('m02_cts_hold_stages.tcl').resolve()))
                    run_stage(command,stage_env,log,timeout,idle_timeout=1800 if routing else None,
                              pass_fds=(lock.fileno(),))
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as error:
                    failure = dict(evidence,stage=target,status='failed',
                                   log=ref(log),reason=str(error),timeoutSeconds=timeout)
                    if isinstance(error,subprocess.TimeoutExpired):
                        failure['expiredAfterSeconds'] = error.timeout
                        failure['timeoutKind'] = 'idle' if routing and error.timeout<timeout else 'total'
                    if routing:
                        from m02_finish_replayed_pair import routing_progress
                        failure['routingProgress'] = routing_progress(log)
                        progress = failure['routingProgress']
                        record_pin_access_classes(failure, target, progress, out/'cts.json', base, log)
                    save(log.with_suffix('.json'),failure)
                    raise
                finally:
                    if target == 'cts' and log.is_file():
                        trees = cts_tree_readback(log)
                        if trees:
                            save(out/(log.stem+'-trees.json'), dict(log=ref(log), trees=trees))
            try:
                verify_placement_constraints(work/'results'/variant, source_sdc, require_final=True,
                                             require_placed=target!='resize')
                verify_stage_output(target,path,base,out)
                if target == 'finish':
                    executables = dict(arg.split('=',1) for arg in base if '=' in arg)
                    results = work/'results'/variant
                    stream = verify_final_gds(results/'6_final.odb',results/'6_final.gds',
                                              executables['OPENROAD_EXE'],executables['KLAYOUT_EXE'])
                    save(out/'gds-readback.json',dict(database=ref(results/'6_final.odb'),gds=ref(results/'6_final.gds'),**stream))
                    report = inspect(work,variant)
            except (OSError,KeyError,ValueError,subprocess.SubprocessError) as error:
                if not reused:
                    save(log.with_suffix('.json'),dict(evidence,stage=target,status='failed',
                         check='output-verification',outputPath=str(path),log=ref(log),reason=str(error)))
                if isinstance(error, ValueError):
                    raise PhysicalOutputRejected(f'{target}: {error}') from error
                raise
            if not reused:
                save(receipt,dict(evidence,output=ref(path)))
        if through_resize:
            return
        save(out/'physical-result.json',dict(**identity,floorplan=ref(layout/'floorplan.json'),
                                              library=inputs['receipt'],result=report))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('floorplan',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--stage-timeout',type=int,default=1800)
    parser.add_argument('--through-resize',action='store_true',help='Publish the resized checkpoint for paired detailed placement')
    parser.add_argument('--sample-requests',type=Path,help='Three assigned seed requests from the sampled floorplan workflow')
    parser.add_argument('--seed',type=int)
    args=parser.parse_args()
    if bool(args.sample_requests)!=(args.seed is not None):
        parser.error('--sample-requests and --seed must be used together')
    sample=None
    if args.sample_requests:
        sample,=[row for row in read(args.sample_requests)['requests'] if row['seed']==args.seed]
    finish(args.floorplan.resolve(),args.out.resolve(),args.stage_timeout,args.through_resize,sample)
