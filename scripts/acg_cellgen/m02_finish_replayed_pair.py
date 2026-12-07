"""Continue two verified native detail placements and compare only complete matched finishes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack, contextmanager, nullcontext
import argparse
import fcntl
import hashlib
import json
import re
import os
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from pathlib import Path
from m02_7t_dff_catalog import read, ref
from m02_compare_finished_coordinate import native_metrics, verify_final_supplies
from m02_effective_reference_policy import verify_stage
from m02_ibex_finish_evidence import inspect, verify_native_seeds, verify_final_gds, verify_guides, verify_route_antennas, verify_routed_database
from m02_ibex_finish_from_floorplan import checked, paired_settings, record_pin_access_classes, run_stage, save
from scan_ibex import validate_route_drc

STAGES = [('cts',['do-cts'],'4_cts.odb'),('grt',['do-grt'],'5_1_grt.odb'),
          ('route',['do-5_2_route'],'5_2_route.odb'),
          ('finish',['do-5_3_fillcell','do-5_route','do-5_route.sdc','do-6_1_fill','do-6_1_fill.sdc','do-6_report','do-gds'],'6_final.gds')]


def clock_placement_stage(root, request, hook):
    native = Path(request['flowSource'])/'scripts/cts.tcl'
    body = native.read_text()
    operation = 'catch { log_cmd detailed_placement } msg'
    if body.count(operation) != 2:
        raise ValueError('Native clock-tree legalization points changed')
    replacement = ('catch {\n    if {[catch {check_placement}]} {source {'+str(hook)+'}}\n'
                   '    if {[catch {check_placement}]} {log_cmd detailed_placement}\n'
                   '    check_placement\n  } msg')
    stage = root/'cts-with-row-initialization.tcl'
    text = body.replace(operation,replacement)
    if stage.exists() and stage.read_text() != text:
        raise ValueError('Clock placement stage changed')
    if not stage.exists():
        stage.write_text(text)
    return stage,ref(native)


def routing_command(base, targets, hook):
    routing_base = [v for v in base if not v.startswith(('RUN_SCRIPT=', 'RUN_LOG_NAME_STEM='))]
    return [*routing_base, 'PRE_GLOBAL_ROUTE_TCL='+str(hook), *targets]


def supply_counts(log, *, require_grid=False):
    lines = log.read_text().splitlines()
    values = {}
    for key in ('M02_PG_CHECKED', 'M02_PG_RECONNECTED'):
        matches = [line.split()[1:] for line in lines if line.startswith(key+' ')]
        if len(matches) != 1 or len(matches[0]) != 1 or not matches[0][0].isdigit():
            raise ValueError('Missing or ambiguous supply result: '+key)
        values[key] = int(matches[0][0])
    if not 0 <= values['M02_PG_RECONNECTED'] <= values['M02_PG_CHECKED'] or not values['M02_PG_CHECKED']:
        raise ValueError('Invalid supply count')
    grid=[line.split()[1:] for line in lines if line.startswith('M02_GRID_CONNECTED ')]
    if require_grid or grid:
        if grid != [['VDD','1'],['VSS','1']]:
            raise ValueError('Expected both placed supply networks to be connected')
        values['connectedGrids']=[name for name,_ in grid]
    return values


def placed_library_views(command, expected, work, variant):
    roles = {'LIB_FILES':'liberty', 'SC_LEF':'lef', 'GDS_FILES':'commonGds'}
    selected = {}
    for name in (*roles, 'WORK_HOME', 'FLOW_VARIANT'):
        values = [arg[len(name)+1:] for arg in command if arg.startswith(name+'=')]
        if len(values) != 1:
            raise ValueError('Expected one placement assignment for '+name)
        selected[name] = values[0]
    if Path(selected['WORK_HOME']).resolve() != work.resolve() or selected['FLOW_VARIANT'] != variant:
        raise ValueError('Placement command selects a different work directory or variant')
    views = {role:ref(Path(selected[key])) for key,role in roles.items()}
    for role,binding in views.items():
        if binding['sha256'] != expected[role]:
            raise ValueError('Placed library view differs for '+role)
    return views


def check_placed_rails(directory, database, side, executable, env):
    script = Path(__file__).with_name('m02_check_paired_rail_contacts.py').resolve()
    output = directory/'placed-rail-contacts.json'
    log = next(directory/f'placed-rails-{i}.log' for i in range(1,10000)
               if not (directory/f'placed-rails-{i}.log').exists())
    run_stage([executable,'-exit','-threads','1','-python',str(script)],
              dict(env,M02_RAIL_DATABASE=str(database),M02_RAIL_BRANCH=side,M02_RAIL_OUTPUT=str(output)),log,300)
    proof = read(output)
    if proof['branch']!=side or proof['database']!=ref(database) or not proof['measurement']['passed']:
        raise ValueError('Placed supply contacts belong to a different branch or database')
    return proof


def library_identity(root, sampled=None):
    from m02_ibex_synthesis_from_export import verify_backend_views
    placements = {}
    for side in ('research','official'):
        placed = read(checked(sampled['branches'][side]) if sampled else root/side/'placed.json')
        placements[side] = read(checked(placed['inputs']))
    research = placements['research']
    checkpoint = checked(research['inputs']['3_4_place_resized.odb'])
    if sampled:
        from m02_sampled_ibex_pairs import assigned_pairs
        from m02_architecture_doe import pair_directory
        sample_root = root.parents[2]
        handoff,layout,pairs = assigned_pairs(sample_root)
        _,expected_settings = next((r,p) for r,p in pairs if r['seed']==sampled['seed'])
        expected_dir = pair_directory(sample_root,handoff)/f"seed-{sampled['seed']}"
        if (root.parent!=expected_dir or sampled['floorplan']!=ref(layout) or sampled['point']!=handoff['point']
                or not checkpoint.is_relative_to(expected_dir/'research/work/results')):
            raise ValueError('Paired placement belongs to another sampled experiment')
        floorplan=read(layout)
    else:
        work = next(p for p in checkpoint.parents if p.name == 'work')
        resize = read(work.parent/'resize.json')
        if checked(resize['output']) != checkpoint:
            raise ValueError('Research placement checkpoint differs from resize output')
        floorplan = read(checked(resize['source']))
    synthesis = read(checked(floorplan['source']))
    inputs = read(checked(synthesis['inputs']))
    if not sampled:
        _, expected_settings = paired_settings(inputs)
    if any(row['settings'] != expected_settings for row in placements.values()):
        raise ValueError('Placement settings differ from frozen reference experiment')
    library = checked(inputs['receipt']).parent
    point = inputs['coordinate']
    if any(value != point for value in (floorplan['coordinate'],read(library/'receipt.json')['coordinate'])):
        raise ValueError('Research library coordinate differs between stages')
    if not sampled and resize['coordinate']!=point:
        raise ValueError('Resize coordinate differs from the selected library')
    _,_,views = verify_backend_views(library,inputs)
    if {role:ref(path) for role,path in views.items()} != inputs['views']:
        raise ValueError('Research library views differ from synthesis')
    official = read(checked(placements['official']['settings']['reference']))
    bindings = {}
    for side, placement in placements.items():
        folder = checked(sampled['branches'][side]).parent if sampled else root/side
        database = checked(read(folder/'placed.json')['database'])
        expected = ({role:view['sha256'] for role,view in inputs['views'].items()} if side=='research' else
                    dict(liberty=official['selectedLibertySha256'],lef=official['selectedLefSha256'],
                         commonGds=official['commonGdsSha256']))
        bindings[side] = placed_library_views(placement['command'],expected,folder/'work',database.parent.name)
    return dict(coordinate=point,libraryReceipt=inputs['receipt'],placedViews=bindings,
                timingLibraries={side:views['liberty'] for side,views in bindings.items()},
                researchViews=inputs['views'],referenceRequest=placements['official']['settings']['reference'])


ROUTE_ITERATION = re.compile(r'\[INFO DRT-0195\] Start (\d+)(?:st|nd|rd|th) ([\w -]+) iteration\.')


def complete_routing_lines(stream, remaining, digest):
    while remaining:
        line = stream.readline(remaining)
        if not line:
            raise ValueError('Routing log truncated during readback')
        remaining -= len(line)
        digest.update(line)
        if line.endswith(b'\n'):
            yield from line.decode(errors='replace').splitlines()


def routing_progress(log, *, current_pass=False):
    """Read a stable prefix of an ORFS log, including logs still being written."""
    result = dict(attempt=log.name,logPath=str(log.resolve()),pinAccessComplete=False)
    digest = hashlib.sha256()
    with log.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        parse_route_lines(complete_routing_lines(stream, size, digest), result, current_pass)
    result.update(bytesRead=size, prefixSha256=digest.hexdigest())
    return result


def parse_route_lines(lines, result, current_pass):
    previous_line = ''
    for line in lines:
        if current_pass and previous_line == '[INFO DRT-0166] Complete pin access.':
            wall = re.match(r'\[INFO DRT-0267\] cpu time = [0-9:]+, elapsed time = (\d+):([0-5]\d):([0-5]\d),',line)
            if wall:
                hours, minutes, seconds = map(int, wall.groups())
                result['nativePinAccessElapsedSeconds'] = hours*3600 + minutes*60 + seconds
        previous_line = line
        if current_pass and line.startswith('M02_GRID_CONNECTED '):
            fields = line.split()
            if fields == ['M02_GRID_CONNECTED', 'VDD', '1']:
                result['connectedSupplyGrids'] = ['VDD']
            elif fields == ['M02_GRID_CONNECTED', 'VSS', '1'] and result.get('connectedSupplyGrids') == ['VDD']:
                result['connectedSupplyGrids'].append('VSS')
        inventory = re.fullmatch(r'Number of (components|nets|terminals):\s+(\d+)', line)
        if inventory:
            result.setdefault('designCounts', {})[inventory[1]] = int(inventory[2])
        match = re.fullmatch(r'\[INFO DRT-0164\] Number of unique instances = (\d+)\.',line)
        if match:
            result['uniqueInstances'] = int(match[1])
        if current_pass and line.startswith('[INFO GRT-0102]'):
            match = re.fullmatch(r'\[INFO GRT-0102\] Start extra iteration (\d+)/(\d+)',line)
            if match and 0 < int(match[1]) <= int(match[2]):
                iteration,limit = map(int,match.groups())
                prior = result.get('globalCongestion',{})
                round_number = prior.get('round',1)
                if iteration==1 and 'iteration' in prior:
                    round_number += 1
                result['globalCongestion'] = dict(round=round_number,iteration=iteration,iterationLimit=limit,
                                                  disabledNdrNets=prior.get('disabledNdrNets',[]))
        if current_pass and line.startswith('[WARNING GRT-0273]') and 'globalCongestion' in result:
            match = re.fullmatch(r'\[WARNING GRT-0273\] Disabled NDR \(to reduce congestion\) for net: (\S+)',line)
            nets = result['globalCongestion']['disabledNdrNets']
            if match and match[1] not in nets:
                nets.append(match[1])
        if current_pass and 'routingPass' in result:
            antenna = re.fullmatch(r'\[INFO GRT-0012\] Found (\d+) antenna violations?\.',line)
            diodes = re.fullmatch(r'\[INFO GRT-0015\] Inserted (\d+) diodes?\.',line)
            if antenna:
                result['lastAntennaCheck'] = dict(afterRoutingPass=result['routingPass'],
                                                 violations=int(antenna[1]))
            check = result.get('lastAntennaCheck', {})
            if diodes and check.get('afterRoutingPass') == result['routingPass']:
                check['insertedDiodes'] = int(diodes[1])
        if current_pass and (restored := re.fullmatch(r'M02_PIN_ACCESS_RESTORED ((?:default-)?grt-\d+\.pin-access\.odb)', line)):
            if result.get('routingPass'):
                raise ValueError('Unexpected repeated initial pin-access restoration')
            result.update(routingPass=1,pinAccessComplete=True,initialRestoredDatabase=restored[1])
        if line=='[INFO DRT-0165] Start pin access.':
            if current_pass:
                result['routingPass']=result.get('routingPass',0)+1
                result.pop('optimization',None)
                result.pop('pinAccessSeconds',None)
                result.pop('pinAccessStep',None)
                result.pop('nativePinAccessElapsedSeconds',None)
                result.pop('lastCompletedIteration',None)
            result.update(pinAccessStarted=True,pinAccessComplete=False,processedPins=0,
                          processedInstancePatterns=0,processedGroups=0)
        count = re.fullmatch(r'\[INFO DRT-(\d{4})\]\s+Complete (\d+) (pins|unique inst patterns|groups)\.',line)
        if count and result.get('pinAccessStarted') and not result['pinAccessComplete']:
            phase = {('0076','pins'):'processedPins', ('0078','pins'):'processedPins',
                     ('0079','unique inst patterns'):'processedInstancePatterns',
                     ('0081','unique inst patterns'):'processedInstancePatterns',
                     ('0082','groups'):'processedGroups', ('0084','groups'):'processedGroups'}.get((count[1],count[3]))
            if phase:
                result[phase] = int(count[2])
                if current_pass:
                    result['pinAccessStep'] = dict(name=count[3], processed=int(count[2]),
                        completed=count[1] in ('0078','0081','0084'), message='DRT-'+count[1])
        if line=='[INFO DRT-0166] Complete pin access.':
            result['pinAccessComplete'] = True
            result.pop('pinAccessStep',None)
        if current_pass and result['pinAccessComplete'] and line.startswith('Took '):
            timing = re.fullmatch(r'Took (\d+) seconds: pin_access(?: .+)?',line)
            if timing:
                result['pinAccessSeconds'] = int(timing[1])
        iteration = ROUTE_ITERATION.fullmatch(line)
        if iteration:
            result['optimization'] = dict(iteration=int(iteration[1]))
            if current_pass:
                result['optimization']['kind']=iteration[2]
        if 'optimization' in result:
            progress = re.fullmatch(r'\s*Completing (\d+)% with (\d+) violations\.',line)
            if progress and int(progress[1]) <= 100:
                result['optimization'].update(percent=int(progress[1]),interimViolations=int(progress[2]))
            complete = re.fullmatch(r'\[INFO DRT-0199\]\s+Number of violations = (\d+)\.',line)
            if complete:
                result['lastCompletedIteration'] = dict(iteration=result['optimization']['iteration'],
                                                        violations=int(complete[1]))
        if line.startswith('[ERROR '):
            result['lastToolError'] = line


def routing_log_lines(log, progress, threads):
    digest = hashlib.sha256()
    with log.open('rb') as stream:
        lines = list(complete_routing_lines(stream, progress['bytesRead'], digest))
    if digest.hexdigest() != progress['prefixSha256']:
        raise ValueError('Routing log changed during readback')
    banners = [line for line in lines if line.startswith('[INFO ORD-0030] Using ')]
    if banners != [f'[INFO ORD-0030] Using {threads} thread(s).']:
        raise ValueError('Native routing thread count differs from prepared pair')
    return lines


def verify_routing_handoff(lines, results, stage, liberty, *, database=None):
    expected_library = checked(liberty)
    loaded = [line.split(maxsplit=1)[1] for line in lines if line.startswith('read_liberty ')]
    if loaded != [str(expected_library)]:
        raise ValueError('Routing loaded a different timing library: ' + str(expected_library))
    source = {'grt': '4_cts', 'route': '5_1_grt'}[stage]
    for command, extension in (('read_db', '.odb'), ('read_sdc', '.sdc')):
        path = database if database is not None and command == 'read_db' else results / (source + extension)
        inputs = [line.split(maxsplit=1)[1].removeprefix('-hier ') for line in lines
                  if line.startswith(command + ' ')]
        if inputs != [str(path)]:
            raise ValueError('Routing read a different input: ' + str(path))


def routing_constraints(directory,stage,parent,database,guides=None):
    readback = read(directory/('clock-readback.json' if stage=='grt' else 'route-guide-readback.json'))
    source_database = Path(parent['output']['path'])
    source_sdc = checked(readback['constraints'])
    if (readback['database'] != parent['output'] or database['sha256'] != parent['output']['sha256']
            or source_sdc != source_database.with_suffix('.sdc')):
        raise ValueError('Routing constraints belong to another checkpoint')
    staged_sdc = ref(Path(database['path']).with_suffix('.sdc'))
    if staged_sdc['sha256'] != readback['constraints']['sha256']:
        raise ValueError('Routing constraints differ from the checkpoint')
    if stage=='route':
        if checked(guides) != Path(database['path']).with_name('route.guide') or guides['sha256'] != readback['guideSha256']:
            raise ValueError('Routing guides differ from the checkpoint')
    return staged_sdc


def latest_routing_progress(root, side, *, directory=None, failures_only=False):
    directory = root/side if directory is None else directory
    # A resumed global route may be newer than an earlier detailed-route attempt.
    attempts = [(p.stat().st_mtime_ns, stage, int(m[1]), p) for stage in ('grt','route')
                for p in directory.glob(stage+'-*.log')
                if not failures_only or p.with_suffix('.failure.json').is_file()
                if (m:=re.fullmatch(stage+r'-(\d+)\.log',p.name))]
    if not attempts:
        return dict(attempt=None)
    _, stage, _, log = max(attempts)
    result = routing_progress(log, current_pass=True)
    result['stage'] = stage
    failure = log.with_suffix('.failure.json')
    if failure.exists():
        receipt = read(failure)
        if receipt['attempt'] != log.name or receipt['branch'] != side or receipt['stage'] != stage or checked(receipt['log']) != log:
            raise ValueError('Routing failure belongs to a different attempt')
        previous, input_key = ('cts','clockDatabase') if stage=='grt' else ('grt','globalRoute')
        checkpoint = checked(receipt['inputCheckpoint'])
        if checkpoint != directory/(previous+'.json'):
            raise ValueError('Routing failure refers to another input checkpoint')
        parent = read(checkpoint)
        database = receipt['inputs'][input_key]
        placement = receipt['inputs']['placement']
        if (parent['placement']['sha256'] != placement['sha256']
                or parent['output']['sha256'] != database['sha256']
                or checked(placement) != directory/'placed.json'):
            raise ValueError('Routing failure inputs differ from the preceding stage')
        if checked(database) != directory/'work/results'/Path(parent['output']['path']).relative_to(
                checked(parent['placement']).parent/'work/results'):
            raise ValueError('Routing input database belongs to another work directory')
        if 'congestionMarkerReports' in receipt['error']:
            markers = receipt['error']['congestionMarkerReports']
            for marker in markers:
                archive = checked(marker['snapshot'])
                if (stage != 'grt' or not re.fullmatch(r'congestion(?:-\d+)?\.rpt', marker['name'])
                        or archive != log.with_suffix('.congestion-markers')/marker['sha256']
                        or marker['snapshot']['sha256'] != marker['sha256']):
                    raise ValueError('Congestion marker report differs from the archived routing attempt')
            from m02_sampled_routing_recovery import congestion_snapshots
            sources = {m['name']:Path(m['snapshot']['path']) for m in markers}
            native, _ = congestion_snapshots(directory, include_hotspots=True, archived_reports=sources)
            summaries = [{k:v for k,v in m.items() if k != 'snapshot'} for m in markers]
            if not markers or native != sorted(summaries, key=lambda item:item['name']):
                raise ValueError('Congestion summary differs from archived native markers')
            result['congestionMarkerReports'] = markers
        if 'congestionDatabase' in receipt['error']:
            grid = receipt['error']['congestionDatabase']
            if stage != 'grt' or checked(grid) != log.with_suffix('.congestion.odb'):
                raise ValueError('Terminal congestion grid belongs to another attempt')
            result['congestionDatabase'] = grid
        staged_sdc = routing_constraints(directory,stage,parent,database,receipt['inputs'].get('routeGuides'))
        result['resumeCheckpoint'] = dict(stage=previous,receipt=receipt['inputCheckpoint'],
                                          database=database,constraints=staged_sdc)
        inputs = receipt['inputs']
        if stage=='grt' and 'accessInputs' in inputs:
            restart = inputs.get('accessRestart')
            if restart or receipt['error'].get('savedPinAccess'):
                origin = checked(restart['failure']) if restart else failure
                cross_policy = bool(restart and restart.get('sourceCapacity')=='default')
                if not cross_policy and origin.parent != directory:
                    raise ValueError('Pin access history belongs to another branch')
                original = read(origin) if restart else receipt
                if cross_policy:
                    validate_capacity_restart(directory,side,inputs)
                else:
                    source = saved_access_database(directory,side,origin,original)
                keys = ['accessWriter','baseHook','supplyHook']
                default_hook = Path(__file__).with_name('m02_checkpoint_clock_control.tcl').resolve()
                if Path(inputs['supplyHook']['path']) != default_hook:
                    keys.extend(('railHook','capacityHook'))
                elif inputs['baseHook'] != ref(default_hook.with_name('m02_pre_grt_supplies.tcl')):
                    raise ValueError('Default pin access checkpoint has different supply rules')
                for key in keys:
                    checked(inputs[key])
                for key in ('native','constraints','liberty','executable'):
                    checked(inputs['accessInputs'][key])
                if inputs['accessInputs']['constraints'] != staged_sdc:
                    raise ValueError('Pin access history has different clock constraints')
                if restart and not cross_policy:
                    native = checked(inputs['accessInputs']['native'])
                    script = checked(restart['stage'])
                    expected = dict(original['inputs'],accessRestart=restart,resumeRules=ref(
                        Path(__file__).with_name('m02_resume_global_route.mk').resolve()),
                        command=resumed_routing_command(original['inputs']['command'],script,native))
                    if (inputs != expected or script != origin.with_name(Path(original['attempt']).stem+'-resume.tcl')
                            or checked(restart['database']) != Path(database['path']).with_name(source.name)
                            or restart['database']['sha256'] != original['error']['savedPinAccess']['sha256']):
                        raise ValueError('Recovered attempt differs from saved pin access')
                result['resumeCheckpoint'] = dict(stage='pin-access',receipt=ref(origin),
                    database=original['error']['savedPinAccess'],constraints=staged_sdc)
        result['failure'] = receipt['error']
    return result


def fixed_routing_progress(pair, side, pin_layer, threads, full_capacity=False, clock_met2=False):
    root = fixed_routing_root(pair, pin_layer, threads, full_capacity, clock_met2)
    progress = latest_routing_progress(root, side)
    directory, original = root/side, pair/side
    for stage, _, name in reversed(STAGES):
        receipt = directory/(stage+'.json')
        if not receipt.is_file():
            continue
        binding = ref(receipt)
        record = read(checked(binding))
        inherited = stage == 'cts' and directory != original
        source = original if inherited else directory
        placed = ref(source/'placed.json')
        if record['placement'] != placed or ref(directory/'placed.json')['sha256'] != placed['sha256']:
            raise ValueError('Fixed routing checkpoint uses a different placement')
        variant = Path(read(checked(placed))['database']['path']).parent.relative_to(original/'work/results')
        if record['output'] != ref(source/'work/results'/variant/name):
            raise ValueError('Fixed routing checkpoint output differs from the branch')
        output = record['output']
        if inherited:
            output = ref(directory/'work/results'/variant/name)
            if output['sha256'] != record['output']['sha256'] or binding['sha256'] != ref(original/receipt.name)['sha256']:
                raise ValueError('Copied clock checkpoint differs from the original')
        progress['archivedCheckpoint'] = dict(stage=stage,receipt=binding,output=output)
        break
    return progress


def prior_terminal_congestion(directory, side, record, before_access_restart=None):
    """Match a fixed candidate's current global-route request to its last completed failure."""
    attempts = [(int(m[1]), path) for path in directory.glob('grt-*.log')
                if (m := re.fullmatch(r'grt-(\d+)\.log',path.name))]
    if not attempts:
        return None
    _, log = max(attempts)
    receipt = log.with_suffix('.failure.json')
    if not receipt.is_file():
        return None
    failure = read(receipt)
    restart = record.get('accessRestart', {})
    # Restoring this very attempt's verified pin access skips work preceding global routing.
    same_source = (before_access_restart is not None and restart.get('failure') == ref(receipt)
                   and not restart.get('sourceCapacity') and failure['inputs'] == before_access_restart)
    if ((failure['inputs'] != record and not same_source) or failure['stage'] != 'grt' or failure['branch'] != side
            or failure['attempt'] != log.name or failure['error']['type'] != 'CalledProcessError'
            or failure['error'].get('phase') != 'execution'):
        return None
    if checked(failure['log']) != log or failure['inputCheckpoint'] != ref(directory/'cts.json'):
        raise ValueError('Archived global route failure differs from its log or clock checkpoint')
    lines = log.read_text().splitlines()
    terminal = next((line for line in reversed(lines) if line.startswith('Error:')), '')
    if (terminal.endswith(' GRT-0116')
            and '[ERROR GRT-0116] Global routing finished with congestion. Check the congestion regions in the DRC Viewer.' in lines):
        return receipt
    return None


def archive_congestion_database(log, clock_database):
    """Keep the terminal grid for diagnosis before the next attempt reuses its output path."""
    lines = log.read_text().splitlines()
    error = '[ERROR GRT-0116] Global routing finished with congestion.'
    if not any(line.startswith(error) for line in lines):
        return None
    start = max(i for i, line in enumerate(lines) if line.startswith(error))
    source = checked(clock_database).with_name('5_1_grt-failed.odb')
    if 'write_db '+str(source) not in lines[start+1:] or not source.is_file():
        return None
    destination = log.with_suffix('.congestion.odb')
    copy_checkpoint(source, destination)
    return ref(destination)


def archive_attempt_markers(directory, log, clock_database, started_ns):
    from m02_sampled_routing_recovery import congestion_snapshots
    variant = checked(clock_database).parent.relative_to(directory/'work/results')
    reports = directory/'work/reports'/variant
    markers, _ = congestion_snapshots(reports, archive=log.with_suffix('.congestion-markers'),
                                      include_hotspots=True, since_ns=started_ns)
    return markers


@contextmanager
def run_native_stage(side, name, directory, record, env, log, timeout, idle_timeout=None, *, pass_fds=()):
    previous={'cts':'placed','grt':'cts','route':'grt','finish':'route'}[name]
    checkpoint=ref(directory/(previous+'.json'))
    phase = 'execution'
    started_ns = time.time_ns()
    try:
        run_stage(record['command'],env,log,timeout,idle_timeout=idle_timeout,pass_fds=pass_fds)
        phase = 'validation'
        yield
    except Exception as error:
        detail=dict(phase=phase,type=type(error).__name__,message=str(error))
        if phase == 'execution' and isinstance(error,subprocess.TimeoutExpired):
            detail.update(seconds=error.timeout,limit='idle' if error.timeout<timeout else 'total',
                          totalLimitSeconds=timeout,idleLimitSeconds=idle_timeout)
        if isinstance(error,subprocess.CalledProcessError):
            detail['exitCode']=error.returncode
        if name in ('grt','route') and log.is_file():
            detail['routingProgress'] = routing_progress(log)
            if phase == 'execution':
                record_pin_access_classes(detail,name,detail['routingProgress'],directory/(previous+'.json'),
                                          record['command'],log)
        if name == 'grt' and phase == 'execution' and isinstance(error,subprocess.CalledProcessError) and log.is_file():
            try:
                grid = archive_congestion_database(log,record['clockDatabase'])
                if grid:
                    detail['congestionDatabase'] = grid
            except (OSError, ValueError) as capture_error:
                detail['congestionDatabaseError'] = str(capture_error)
        if name == 'grt' and phase == 'execution' and 'clockDatabase' in record:
            try:
                markers = archive_attempt_markers(directory, log, record['clockDatabase'], started_ns)
                if markers:
                    detail['congestionMarkerReports'] = markers
            except (OSError, ValueError) as capture_error:
                detail['congestionMarkerError'] = str(capture_error)
        if 'accessWriter' in record and log.with_suffix('.pin-access.odb').is_file():
            detail['savedPinAccess'] = ref(log.with_suffix('.pin-access.odb'))
        save(log.with_suffix('.failure.json'),dict(branch=side,stage=name,attempt=log.name,
             inputCheckpoint=checkpoint,inputs=record,log=ref(log) if log.is_file() else None,error=detail))
        raise


@contextmanager
def collect_branch_execution_failure(side, failures):
    """Let the other library run this stage after a native tool failure."""
    try:
        yield
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        failures[side] = error


@contextmanager
def branch_lock(root, branch):
    # Older workers hold an exclusive finish.lock for the entire run.
    with ExitStack() as stack:
        common = stack.enter_context((root/'finish.lock').open('a'))
        fcntl.flock(common, fcntl.LOCK_EX if branch == 'both' else fcntl.LOCK_SH)
        descriptors = [common.fileno()]
        if branch != 'both':
            selected = stack.enter_context((root/branch/'finish.lock').open('a'))
            fcntl.flock(selected, fcntl.LOCK_EX)
            descriptors.append(selected.fileno())
        yield tuple(descriptors)


def resolved_make_inputs(command, keys):
    with TemporaryDirectory() as tmp:
        audit = Path(tmp)/'conditions.mk'
        audit.write_text(''.join('$(info M02_CONDITION_'+k+'=$('+k+'))\n' for k in keys)
                         +'.PHONY: m02-compare-conditions\nm02-compare-conditions:\n\t@true\n')
        makefiles = [] if '-f' in command else ['-f','Makefile']
        result = subprocess.run([*command,*makefiles,'-f',str(audit),'m02-compare-conditions'],
                                capture_output=True,text=True,timeout=60,check=True)
    rows = [line.removeprefix('M02_CONDITION_').split('=',1) for line in result.stdout.splitlines()
            if line.startswith('M02_CONDITION_')]
    values = {k:v.split() for k,v in rows}
    if len(rows)!=len(keys) or set(values)!=set(keys):
        raise ValueError('Incomplete Make variable readback')
    return values


def research_stream_options(command, directory, recorded=None):
    """Bind the DEF reader grid to the single merged research GDS before stream-out."""
    from decimal import Decimal
    from xml.etree import ElementTree
    from common_gds_assembly import parse

    target = directory/'research-stream-grid.lyt'
    option = 'KLAYOUT_TECH_FILE='+str(target.resolve())
    if recorded is not None and option not in recorded:
        return []  # Historical finishes still undergo the original placement readback.
    values = resolved_make_inputs(command, ('GDS_FILES','KLAYOUT_TECH_FILE'))
    gds, = values['GDS_FILES']
    template, = values['KLAYOUT_TECH_FILE']
    _, _, grid, _ = parse(Path(gds).read_bytes())
    tree = ElementTree.parse(template)
    element = tree.find('./reader-options/lefdef/dbu')
    if element is None:
        raise ValueError('Technology is missing the DEF reader grid')
    if Decimal(element.text) == grid:
        return []
    element.text = str(grid)
    content = ElementTree.tostring(tree.getroot(), encoding='utf-8', xml_declaration=True)
    if target.exists() or recorded is not None:
        if target.read_bytes() != content:
            raise ValueError('Research stream technology differs from the library grid or platform template')
    else:
        target.write_bytes(content)
    return [option]


def verify_run_conditions(command, settings):
    """Resolve the actual branch Make variables and authenticate its design and scoring inputs."""
    from paired_ibex import design_conditions, PAIR_CONDITION_KEYS
    baseline = read(checked(settings['reference']))
    if settings['seed'] != baseline['seed'] or settings['activity'] != baseline['activity']:
        raise ValueError('Seed or activity differs from reference request')
    bindings = dict(baseline['frozenInputs'], **settings['hooks'])
    seeds = ('GPL_RANDOM_SEED','GRT_SEED','OR_SEED')
    keys = (*PAIR_CONDITION_KEYS, *bindings, *seeds)
    values = resolved_make_inputs(command, keys)
    if design_conditions(values)!=settings['conditions']:
        raise ValueError('Resolved RTL or placement conditions differ')
    if any(values[k]!=[str(baseline['seed'])] for k in seeds):
        raise ValueError('Resolved implementation seed differs')
    for key,item in bindings.items():
        if values[key]!=[str(checked(item))]:
            raise ValueError('Resolved branch input differs: '+key)
    if bindings['SDC_FILE']!=baseline['renderedSdc']:
        raise ValueError('Resolved constraint differs from reference SDC')
    return dict(reference=settings['reference'],rtl=[ref(Path(v)) for v in values['VERILOG_FILES']],
                placement=settings['conditions'],seed=baseline['seed'],activity=baseline['activity'],files=bindings)


def finish_library_inputs(command, selected, work, variant):
    targets = STAGES[-1][1]
    if command[-len(targets):] != targets:
        raise ValueError('Unexpected final report targets')
    roles = dict(LIB_FILES='liberty', BC_LIB_FILES='liberty', WC_LIB_FILES='liberty',
                 TC_LIB_FILES='liberty', SC_LEF='lef', GDS_FILES='commonGds')
    empty = ('ADDITIONAL_LIBS','ADDITIONAL_FAST_LIBS','ADDITIONAL_SLOW_LIBS','ADDITIONAL_TYP_LIBS',
             'BLOCK_FAST_LIBS','BLOCK_SLOW_LIBS','BLOCK_TYP_LIBS','ADDITIONAL_LEFS','BLOCK_LEFS',
             'ADDITIONAL_GDS','BLOCK_GDS','DFF_LIB_FILE')
    expected = {key:[str(checked(selected[role]))] for key,role in roles.items()}
    expected.update({key:[] for key in empty}, WORK_HOME=[str(work)], FLOW_VARIANT=[variant])
    actual = resolved_make_inputs(command[:-len(targets)], tuple(expected))
    for key in expected:
        if actual[key]!=expected[key]:
            raise ValueError('Final implementation selected a different input: '+key)
    return dict(views=selected, variables=actual)


def branch_seed_evidence(directory, work, variant):
    placed = read(directory/'placed.json')
    placement = read(checked(placed['inputs']))
    checkpoint = checked(placement['inputs']['3_4_place_resized.odb'])
    upstream = next(parent for parent in checkpoint.parents if parent.name == 'work')
    source_variant = checkpoint.parent.relative_to(upstream/'results')
    evidence = verify_native_seeds(upstream/'logs'/source_variant, work/'logs'/variant,
                                   placement['settings']['seed'])
    return dict(evidence, placementInputs=placed['inputs'])


def record_branch_metrics(directory, libraries, *, side=None, verify_existing=False):
    """Bind the single-branch PPA to the finished stream and archived native reports."""
    finish = directory/'native-finish.json'
    geometry = directory/'gds-readback.json'
    native, stream = read(finish), read(geometry)
    work, variant = Path(native['work']), Path(native['variant'])
    if work.resolve() != (directory/'work').resolve() or not stream['placementMatchesDatabase']:
        raise ValueError('Final geometry belongs to a different physical run')
    for name, key in [('6_final.gds','gds'),('6_final.odb','database')]:
        source = work/'results'/variant/name
        archived = native['nativeArtifacts'][str(source.relative_to(work))]
        if source.resolve() != checked(stream[key]).resolve() or stream[key]['sha256'] != archived['sha256']:
            raise ValueError('Final geometry differs from native finish')
    metrics = native_metrics(native)
    receipt = directory/'finish.json'
    stage = read(receipt)
    if stage['placement']!=ref(directory/'placed.json') or stage['output']!=stream['gds']:
        raise ValueError('Final stage differs from archived placement or stream')
    side = side or directory.name
    source = libraries['libraryReceipt' if side=='research' else 'referenceRequest']
    checked(source)
    used = finish_library_inputs(stage['command'], libraries['placedViews'][side], work, variant.name)
    seeds = branch_seed_evidence(directory,work,variant)
    ppa = dict(native=ref(finish),geometry=ref(geometry),metrics=metrics,
               branch=side,coordinate=libraries['coordinate'],source=source,stage=ref(receipt),libraryInputs=used)
    if verify_existing:
        if read(directory/'native-seeds.json') != seeds or read(directory/'ppa.json') != ppa:
            raise ValueError('Archived branch result differs from its native evidence')
    else:
        save(directory/'native-seeds.json',seeds)
        save(directory/'ppa.json',ppa)
    return metrics


def copy_checkpoint(source, destination):
    """Verify any prior copy before resuming; publish new files atomically."""
    if not destination.exists():
        with TemporaryDirectory(dir=destination.parent) as tmp:
            pending = Path(tmp)/destination.name
            shutil.copyfile(source,pending)
            if ref(pending)['sha256'] != ref(source)['sha256']:
                raise ValueError('Checkpoint copy differs: '+str(source))
            pending.rename(destination)
    elif ref(destination)['sha256'] != ref(source)['sha256']:
        raise ValueError('Previously staged checkpoint differs: '+str(destination))


def resumed_routing_command(command, stage, native):
    if command[-1:] != ['do-grt'] or stage.suffix != '.tcl':
        raise ValueError('Unexpected global routing resume command')
    rules = Path(__file__).with_name('m02_resume_global_route.mk').resolve()
    makefile = [] if '-f' in command else ['-f','Makefile']
    stem = os.path.relpath(stage.with_suffix(''),native.parent)
    return [*command[:-1],*makefile,'-f',str(rules),'M02_RESUME_SCRIPT_STEM='+stem,'m02-resume-global-route']


def saved_access_lines(directory, failure, log, marker, *, archive=False):
    # ORFS writes the OpenROAD banner to its native log and the attempt-specific save to both logs.
    wrapper = log.read_text().splitlines()
    if any(line.startswith('[INFO ORD-0030] Using ') for line in wrapper):
        return routing_log_lines(log, routing_progress(log), 4)
    database = checked(failure['inputs']['clockDatabase'])
    variant = database.parent.relative_to(directory/'work/results')
    stored = log.with_suffix('.pin-access-native.log')
    native = stored if stored.is_file() else directory/'work/logs'/variant/'5_1_grt.log'
    lines = routing_log_lines(native, routing_progress(native), 4)

    def access_sequence(records):
        starts = [i for i, line in enumerate(records) if line.startswith('read_liberty ')]
        if len(starts)!=1 or records.count(marker)!=1 or records.index(marker)<=starts[0]:
            raise ValueError('Native pin access log belongs to another attempt')
        return records[starts[0]:records.index(marker)+1]

    if access_sequence(lines) != access_sequence(wrapper):
        raise ValueError('Native and wrapper pin access transcripts differ')
    if archive and native != stored:
        copy_checkpoint(native, stored)
        if stored.read_text().splitlines()!=lines:
            raise ValueError('Native routing log changed while archiving')
    return lines


def saved_access_database(directory, side, path, failure, *, archive=False):
    log = checked(failure['log'])
    source = checked(failure['error']['savedPinAccess'])
    if (log.with_suffix('.failure.json') != path or failure['attempt'] != log.name
            or failure['branch'] != side or failure['stage'] != 'grt'
            or source != log.with_suffix('.pin-access.odb')
            or checked(failure['inputCheckpoint']) != directory/'cts.json'):
        raise ValueError('Pin access checkpoint belongs to a different routing attempt')
    marker = 'M02_PIN_ACCESS_SAVED '+str(source)
    lines = saved_access_lines(directory, failure, log, marker, archive=archive)
    if lines.count(marker) != 1:
        raise ValueError('Expected a completed native pin access save')
    prefix = lines[:lines.index(marker)]
    access = 'pin_access -via_in_pin_bottom_layer met2'
    done = '[INFO DRT-0166] Complete pin access.'
    if prefix.count(access)!=1 or prefix.count(done)!=1 or prefix.index(access)>=prefix.index(done):
        raise ValueError('Saved database lacks completed met2 pin access')
    return source


def write_access_resume_stage(native,stage,database):
    original = native.read_text()
    load = 'load_design 4_cts.odb 4_cts.sdc'
    access = '  log_cmd pin_access {*}$additional_args'
    if original.count(load)!=1 or original.count(access)!=1:
        raise ValueError('Native routing load or pin access command changed')
    guard = '  if {[list {*}$additional_args] ne {-via_in_pin_bottom_layer met2}} {error "Recovered pin policy differs"}'
    body = original.replace(load,'load_design '+database.name+' 4_cts.sdc').replace(access,guard+'\n  puts "M02_PIN_ACCESS_RESTORED '+database.name+'"')
    if stage.exists() and stage.read_text()!=body:
        raise ValueError('Recovered global routing script changed')
    if not stage.exists():
        stage.write_text(body)


def access_restart(directory, side, record, results, native, *, required=None):
    """Prepare the original global-route script with only its validated access pass replaced."""
    failures = [p for p in directory.glob('grt-*.failure.json')
                if re.fullmatch(r'grt-\d+\.failure\.json',p.name)]
    failures.sort(key=lambda p:int(p.name.split('-')[1].split('.')[0]),reverse=True)
    if required is not None:
        selected = checked(required)
        if selected not in failures:
            raise ValueError('Pin access failure is outside the routing branch')
        failures = [selected]
    for path in failures:
        failure = read(path)
        saved = failure['error'].get('savedPinAccess')
        if not saved or failure['inputs'] != record:
            continue
        source = saved_access_database(directory,side,path,failure,archive=True)
        log = Path(failure['log']['path'])
        database = results/source.name
        copy_checkpoint(source,database)
        stage = directory/(log.stem+'-resume.tcl')
        write_access_resume_stage(native,stage,database)
        return dict(failure=ref(path),database=ref(database),stage=ref(stage))
    if required is not None:
        raise ValueError('Saved routing inputs changed')
    return None


def default_access_for_full_capacity(directory, side, target, results, native, *, required=None, verify_only=False):
    """Reuse a sibling's met2 access only when the placement, clock and all routing inputs match."""
    pair = directory.parents[1]
    donor = fixed_routing_root(pair, 'met2', 4)/side
    clock_met2 = 'clockRoutingHook' in target
    if directory != fixed_routing_root(pair, 'met2', 4, True, clock_met2)/side:
        raise ValueError('Full-capacity destination belongs to another pair')
    paths = [p for p in donor.glob('grt-*.failure.json') if re.fullmatch(r'grt-\d+\.failure\.json', p.name)]
    paths.sort(key=lambda p: int(p.name.split('-')[1].split('.')[0]))
    if required:
        chosen = checked(required)
        if chosen not in paths:
            raise ValueError('Required default access belongs to another branch')
        paths = [chosen]
    hooks = Path(__file__).resolve().parent
    wrapper = hooks/('m02_checkpoint_clock_met2.tcl' if clock_met2 else 'm02_checkpoint_full_capacity.tcl')
    if clock_met2 and target['clockRoutingHook'] != ref(wrapper):
        raise ValueError('Unexpected clock routing hook')
    if target['baseHook'] != ref(hooks/'m02_paired_full_capacity.tcl') or target['supplyHook'] != ref(wrapper):
        raise ValueError('Unexpected destination routing hooks')
    for path in reversed(paths):
        failure = read(path)
        if not failure['error'].get('savedPinAccess'):
            continue
        if ref(donor/'cts.json')['sha256'] != ref(directory/'cts.json')['sha256']:
            continue
        expected = dict(target)
        expected.pop('clockRoutingHook', None)
        expected['baseHook'] = expected.pop('railHook')
        if expected.pop('capacityHook') != ref(hooks/'m02_full_routing_capacity.tcl'):
            raise ValueError('Unexpected full-capacity policy')
        expected['supplyHook'] = ref(hooks/'m02_checkpoint_clock_control.tcl')
        expected['accessInputs'] = dict(target['accessInputs'])
        for field, dest in [('placement',expected), ('clockDatabase',expected), ('constraints',expected['accessInputs'])]:
            bound = dest[field]
            counterpart = donor/checked(bound).relative_to(directory)
            if not counterpart.is_file() or ref(counterpart)['sha256'] != bound['sha256']:
                break
            dest[field] = ref(counterpart)
        else:
            replacements = {'WORK_HOME='+str(directory/'work'):'WORK_HOME='+str(donor/'work'),
                            'PRE_GLOBAL_ROUTE_TCL='+target['supplyHook']['path']:
                            'PRE_GLOBAL_ROUTE_TCL='+expected['supplyHook']['path']}
            if any(target['command'].count(arg)!=1 for arg in replacements):
                raise ValueError('Ambiguous destination routing command')
            expected['command'] = [replacements.get(arg,arg) for arg in target['command']]
            if expected != failure['inputs']:
                continue
            source = saved_access_database(donor,side,path,failure,archive=not verify_only)
            database = results/('default-'+source.name)
            stage = directory/('default-'+path.name.split('.')[0]+'-resume.tcl')
            if verify_only:
                if not stage.is_file() or ref(database)['sha256'] != failure['error']['savedPinAccess']['sha256']:
                    raise ValueError('Missing or different restored capacity checkpoint')
            else:
                copy_checkpoint(source,database)
            write_access_resume_stage(native,stage,database)
            return dict(failure=ref(path),database=ref(database),stage=ref(stage),sourceCapacity='default')
    if required:
        raise ValueError('Required default pin-access inputs changed')
    return None


def validate_capacity_restart(directory, side, inputs):
    """Rebuild the native command and check a recorded cross-policy recovery without staging work."""
    target = dict(inputs)
    restart = target.pop('accessRestart')
    rules = Path(__file__).with_name('m02_resume_global_route.mk').resolve()
    if target.pop('resumeRules') != ref(rules):
        raise ValueError('Unexpected resume Makefile')
    native = checked(target['accessInputs']['native'])
    stage = checked(restart['stage'])
    dispatched = target['command']
    stem = 'M02_RESUME_SCRIPT_STEM='+os.path.relpath(stage.with_suffix(''),native.parent)
    if dispatched[-4:] != ['-f',str(rules),stem,'m02-resume-global-route']:
        raise ValueError('Unexpected resumed routing target')
    source_command = read(checked(restart['failure']))['inputs']['command']
    extra = 4 if '-f' in source_command else 6
    target['command'] = dispatched[:-extra]+['do-grt']
    if resumed_routing_command(target['command'],stage,native) != dispatched:
        raise ValueError('Recovered routing command changed')
    results = checked(target['clockDatabase']).parent
    verified = default_access_for_full_capacity(directory,side,target,results,native,
                                                required=restart['failure'],verify_only=True)
    if restart != verified:
        raise ValueError('Recovered capacity record differs from its source')


def verify_cts_constraints(placement, clock_tree):
    """The fixed Ibex flow propagates its clock while retaining placement constraints."""
    def commands(path):
        return [line.strip() for line in path.read_text().splitlines()
                if line.strip() and not line.lstrip().startswith('#')]

    before = commands(placement)
    after = commands(clock_tree)
    propagated = 'set_propagated_clock [get_clocks {core_clk}]'
    if after.count(propagated) != 1:
        raise ValueError('Missing or ambiguous propagated Ibex core clock')
    if propagated not in before:
        after.remove(propagated)
    if before != after:
        raise ValueError('Clock-tree constraints differ from verified placement constraints')


def stage_clock_readback(original, directory):
    name = 'clock-readback.json'
    target = directory/name
    if target.is_file():
        current, archived = read(original/name), read(target)
        for record in (current, archived):
            log = checked(record['log'])
            if log.parent != original or not re.fullmatch(r'check-clock-placement-\d+\.log',log.name):
                raise ValueError('Clock verification log belongs to another placement')
        if current['log']['sha256'] != archived['log']['sha256'] or dict(current,log=archived['log']) != archived:
            raise ValueError('Staged clock verification differs from current readback')
        return
    copy_checkpoint(original/name,target)


def stage_routing_checkpoint(original, directory, variant):
    results = directory/'work/results'/variant
    results.mkdir(parents=True,exist_ok=True)
    stage = read(original/'cts.json')
    clocks = read(original/'clock-readback.json')
    rails = read(original/'placed-rail-contacts.json')
    if (stage['placement']!=ref(original/'placed.json') or stage['output']!=clocks['database']
            or rails['database']!=stage['output'] or rails['branch']!=directory.name
            or not rails['measurement']['passed'] or clocks['branches']<=0 or clocks['loadPins']<=0):
        raise ValueError('Clock tree or supply readback differs from placement')
    placement_sdc = checked(read(original/'placed.json')['constraints'])
    if placement_sdc != original/'work/results'/variant/'3_place.sdc':
        raise ValueError('Placement constraints belong to a different physical run')
    verify_cts_constraints(placement_sdc, checked(clocks['constraints']))
    for binding,name in ((stage['output'],'4_cts.odb'),(clocks['constraints'],'4_cts.sdc')):
        source = checked(binding)
        if source != original/'work/results'/variant/name:
            raise ValueError('Clock checkpoint belongs to a different physical run')
        copy_checkpoint(source,results/name)
    stage_clock_readback(original,directory)
    for name in ('placed.json','cts.json','placed-rail-contacts.json'):
        copy_checkpoint(original/name,directory/name)
    if directory.name=='official':
        verify_stage(stage['command'],results/'4_cts.odb',directory/'cts-cell-policy.json')
    return results


def verify_pin_layer(log, stage, layer):
    command = 'pin_access' if stage=='grt' else 'detailed_route'
    lines = [line.split() for line in log.read_text().splitlines() if line.split()[:1]==[command]]
    flag = '-via_in_pin_bottom_layer'
    if not lines or any(args.count(flag)!=1 or args[args.index(flag)+1:][:1]!=[layer] for args in lines):
        raise ValueError('Missing or different executed pin-access policy in '+str(log))


def verify_full_capacity(lines, *, restored=None):
    marker = 'M02_PIN_ACCESS_RESTORED '+restored if restored else 'pin_access -via_in_pin_bottom_layer met2'
    if lines.count(marker)!=1 or (restored and any(line.startswith('pin_access ') for line in lines)):
        raise ValueError('Expected one matching pin access operation')
    access = lines.index(marker)
    adjustments = [line for line in lines[:access] if line.startswith('set_global_routing_layer_adjustment ')]
    full = 'set_global_routing_layer_adjustment met1-met5 0.0'
    if adjustments.count(full) != 1 or adjustments[-1] != full:
        raise ValueError('Missing full SKY130 routing capacity before pin access')

    routes = [i for i, line in enumerate(lines) if line.split()[:1] == ['global_route']]
    if not routes or routes[0] <= access:
        raise ValueError('Expected global routing after pin access')
    for line in lines[access + 1:routes[-1]]:
        if line.split()[:1] == ['set_global_routing_layer_adjustment'] and line.strip() != full:
            raise ValueError('Routing capacity changed before global routing finished')


def verify_clock_met2(lines):
    markers = [line for line in lines if line.startswith('M02_CLOCK_RANGE ')]
    setting = 'set_routing_layers -clock met2-met5'
    if markers != ['M02_CLOCK_RANGE met3-met5', 'M02_CLOCK_RANGE met2-met5'] or lines.count(setting) != 1:
        raise ValueError('Unexpected native met2 clock routing policy')
    cut = lines.index(markers[-1])
    if not lines.index(markers[0]) < lines.index(setting) < cut or any(
            x.startswith('global_route ') for x in lines[:cut]) or any(
            x.startswith('set_routing_layers ') and '-clock' in x.split() for x in lines[cut:]):
        raise ValueError('Clock routing policy changed or was applied after routing')


def require_finished_branches(root, sampled=None):
    """Require both native checkpoint chains before collecting a separately run pair."""
    missing = []
    for side in ('official','research'):
        directory = root/side
        if sampled:
            placement = checked(sampled['branches'][side]).resolve()
            if (placement.name != 'placed.json' or placement.parent.parent != directory.resolve()
                    or not placement.parent.name.startswith('attempt-')):
                raise ValueError('Final checkpoint belongs to another sampled branch')
            directory = placement.parent
        missing.extend(str((directory/(name+'.json')).relative_to(root))
                       for name,_,_ in STAGES if not (directory/(name+'.json')).is_file())
    if missing:
        raise ValueError('Paired collection needs native checkpoints: '+', '.join(missing))


def fixed_routing_root(root, pin_layer, threads, full_capacity=False, clock_met2=False):
    if clock_met2 and not full_capacity:
        raise ValueError("Clock met2 trial requires full routing capacity")
    if full_capacity:
        if (pin_layer,threads) != ('met2',4):
            raise ValueError('Full-capacity paired routing requires four threads and met2')
        folder = 'routing-via-in-pin-met2-4threads-full-capacity'
        return root/(folder+'-clock-met2' if clock_met2 else folder)
    if threads not in (1, 4) or (threads == 4 and pin_layer != 'met2'):
        raise ValueError('Four-thread routing requires the met2 checkpoint configuration')
    if pin_layer is None:
        return root
    if pin_layer != 'met2':
        raise ValueError('Unsupported pin-access layer')
    return root/('routing-via-in-pin-met2' if threads == 1 else 'routing-via-in-pin-met2-4threads')


def run_pair(root, branch='both', through='finish', pin_layer=None, collect_finished=False, threads=1, *, stage_timeout=None, full_capacity=False, clock_met2=False, sampled=None, refresh_partial=None, reuse_congestion=False):
    if stage_timeout is not None and stage_timeout <= 0:
        raise ValueError('Stage timeout must be positive')
    options = dict(stage_timeout=stage_timeout, full_capacity=full_capacity)
    if clock_met2:
        options["clock_met2"] = True
    if reuse_congestion:
        options['reuse_congestion'] = True
    if sampled is not None:
        if pin_layer is not None or threads != 1 or full_capacity:
            raise ValueError('Sampled row placement requires its original routing conditions')
        options['sampled'] = sampled
    if branch!='both' or through!='finish' or collect_finished or (sampled is None and threads != 4):
        return run_stages(root,branch,through,pin_layer,collect_finished,threads,**options)

    with ExitStack() as stack:
        if sampled is not None:
            lock = stack.enter_context((root/'paired-workers.lock').open('a'))
            fcntl.flock(lock, fcntl.LOCK_EX)
        # Compare both resolved Make configurations before either branch starts routing.
        run_stages(root,'both','cts',pin_layer,False,threads,**options)
        pending = ('research', 'official')
        if sampled is not None:
            from m02_replay_paired_detail_place import sampled_routing_progress
            progress = sampled_routing_progress(root.parent, sampled, sampled['seed'])
            if progress:
                if checked(progress['placement']) != root.resolve()/'paired-placement.json' or read(root/'paired-placement.json') != sampled:
                    raise ValueError('Paired retry belongs to another placement')
                pending = tuple(side for side in pending if 'finalResult' not in progress['branches'][side])
        else:
            routed = fixed_routing_root(root,pin_layer,threads,full_capacity,clock_met2)
            finished = [side for side in pending if (routed/side/'ppa.json').is_file()]
            if finished:
                libraries = read(routed/'checkpoint-both-cts.json')['libraries']
                for side in finished:
                    if ref(root/side/'placed.json')['sha256'] != ref(routed/side/'placed.json')['sha256']:
                        raise ValueError('Archived branch uses a different placement')
                    record_branch_metrics(routed/side,libraries,verify_existing=True)
                pending = tuple(side for side in pending if side not in finished)
        with ThreadPoolExecutor(max_workers=2) as executor:
            branches = {executor.submit(run_stages,root,side,'finish',pin_layer,False,threads,**options):side
                        for side in pending}
            failures = {}
            for future in as_completed(branches):
                side = branches[future]
                try:
                    future.result()
                except Exception as error:
                    failures[side] = error
                    continue
                if refresh_partial and any(not other.done() for other in branches):
                    try:
                        refresh_partial()
                    except Exception as error:
                        # The enclosing campaign refreshes again after both branches return.
                        print(f'Partial results refresh failed after {side} finished: {error}',file=sys.stderr,flush=True)
        if failures:
            detail = ', '.join(f'{side}: {error}' for side,error in failures.items())
            raise RuntimeError('Paired implementation failed: '+detail) from next(iter(failures.values()))
        return run_stages(root,'both','finish',pin_layer,True,threads,**options)


def run_stages(root, branch, through, pin_layer, collect_finished, threads, *, sampled=None, stage_timeout=None, full_capacity=False, clock_met2=False, prepare_global_route=False, reuse_congestion=False):
    if prepare_global_route and (branch not in ('research','official') or through!='grt' or not pin_layer or sampled or collect_finished):
        raise ValueError('Preparing a global route requires one fixed clock-tree branch through grt')
    original_root = root
    root = fixed_routing_root(original_root, pin_layer, threads, full_capacity, clock_met2)
    if pin_layer is not None:
        for side in ('research','official'):
            (root/side).mkdir(parents=True,exist_ok=True)
    if branch not in ('both','research','official') or through not in {s[0] for s in STAGES}:
        raise ValueError('Unknown physical branch or checkpoint')
    if collect_finished and (branch != 'both' or through != 'finish'):
        raise ValueError('Paired collection requires both branches through finish')
    with branch_lock(root, branch) as locks:
        if collect_finished:
            require_finished_branches(root,sampled)
        libraries = library_identity(original_root,sampled) if sampled else library_identity(original_root)
        contexts = {}
        pair = None
        for side in ('research','official'):
            directory = root/side
            original = original_root/side
            if sampled:
                directory = original = checked(sampled['branches'][side]).parent
            placed = read(original/'placed.json')
            inputs = read(checked(placed['inputs']))
            source = checked(placed['database'])
            for name in ('3_4_place_resized.odb','2_floorplan.sdc'):
                upstream = checked(inputs['inputs'][name])
                if ref(source.parent/name)['sha256'] != ref(upstream)['sha256']:
                    raise ValueError('Copied placement input differs: '+name)
            checked(placed['constraints'])
            checked(placed['readback'])
            hook = checked(inputs['seedHook'])
            request = read(checked(inputs['settings']['reference']))
            variables = dict(s.split('=',1) for s in inputs['command'] if '=' in s)
            if (inputs['branch'] != side or variables['PRE_DETAIL_PLACE_TCL'] != str(hook)
                    or variables['DETAIL_PLACEMENT_ARGS'] != '-incremental'):
                raise ValueError('Unmatched detailed-placement policy')
            identity = dict(settings=inputs['settings'],hook=inputs['seedHook'])
            if 'placementStage' in inputs:
                if variables.get('RUN_SCRIPT') != str(checked(inputs['placementStage'])) or variables.get('ENABLE_DPO') != '0':
                    raise ValueError('Different placement stage selected')
                checked(inputs['nativeStage'])
                identity.update(stage=inputs['placementStage'],nativeStage=inputs['nativeStage'],enableDpo=False)
            if pair is not None and pair != identity:
                raise ValueError('Branch conditions differ')
            pair = identity
            for name in ('OR_SEED','GRT_SEED','GPL_RANDOM_SEED'):
                if variables[name] != str(pair['settings']['seed']):
                    raise ValueError('Seed differs: '+name)
            for key,binding in pair['settings']['hooks'].items():
                if variables[key] != str(checked(binding)):
                    raise ValueError('Report hook differs: '+key)
            if branch not in ('both', side):
                continue
            python = checked(request['pythonExecutable'])
            locked = directory/'locked-bin'
            locked.mkdir(exist_ok=True)
            link = locked/'python3'
            if not link.exists():
                link.symlink_to(python)
            if link.resolve() != python.resolve():
                raise ValueError('Interpreter binding changed')
            work = directory/'work'
            variant = source.parent.relative_to(original/'work/results')
            if inputs['command'][-2:]!=['run','do-3_place']:
                raise ValueError('Unexpected upstream placement entry')
            native_base=[v for v in inputs['command'][:-2] if not v.startswith(('RUN_SCRIPT=','RUN_LOG_NAME_STEM='))]
            if side=='official':
                verify_stage(inputs['command'],source,directory/'placement-cell-policy.json')
            results = source.parent
            if pin_layer:
                results = stage_routing_checkpoint(original,directory,variant)
                native_base = [arg for arg in native_base if not arg.startswith(('WORK_HOME=','VIA_IN_PIN_MIN_LAYER='))]
                native_base += ['WORK_HOME='+str(work),'VIA_IN_PIN_MIN_LAYER='+pin_layer]
                if threads == 4:
                    native_base = [arg for arg in native_base if not arg.startswith('NUM_CORES=')]
                    native_base.append('NUM_CORES=4')
            contexts[side] = (directory,results,variant,native_base,
                              dict(os.environ,PATH=str(locked)+os.pathsep+os.environ['PATH']),request,hook)
        conditions = {}
        for side,(directory,_,_,command,_,_,_) in contexts.items():
            proof = verify_run_conditions(command, pair['settings'])
            if pin_layer:
                policy = resolved_make_inputs(command,('VIA_IN_PIN_MIN_LAYER','VIA_IN_PIN_MAX_LAYER'))
                if policy != {'VIA_IN_PIN_MIN_LAYER':[pin_layer],'VIA_IN_PIN_MAX_LAYER':[]}:
                    raise ValueError('Effective routing layer policy differs')
                proof['routingLayers'] = policy
            if threads == 4:
                if resolved_make_inputs(command, ('NUM_CORES',)) != {'NUM_CORES': ['4']}:
                    raise ValueError('Resolved routing thread count differs')
                proof['routingThreads'] = threads
            if full_capacity:
                proof['routingCapacity'] = ref(Path(__file__).with_name('m02_full_routing_capacity.tcl').resolve())
            if clock_met2:
                proof['clockRoutingHook'] = ref(Path(__file__).with_name('m02_checkpoint_clock_met2.tcl').resolve())
            save(directory/'resolved-comparison-inputs.json',proof)
            conditions[side] = proof
        if len(conditions)==2 and conditions['official']!=conditions['research']:
            raise ValueError('Resolved physical experiment inputs differ between branches')
        metrics = {}
        failures = {}
        failure_stages = {}
        for name,targets,product in STAGES:
            for side,(directory,results,variant,base,env,request,hook) in contexts.items():
                if side in failures:
                    continue
                receipt = directory/(name+'.json')
                if pin_layer and name=='cts':
                    if not sampled and not full_capacity:
                        grt_hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
                        plan = dict(command=routing_command(base,['do-grt'],grt_hook),
                                    placement=ref(directory/'placed.json'),supplyHook=ref(grt_hook),
                                    clockDatabase=ref(results/'4_cts.odb'))
                        destination = directory/'planned-global-route.json'
                        if destination.exists() and read(destination)!=plan:
                            raise ValueError('Staged global route no longer matches its original inputs')
                        if not destination.exists():
                            save(destination,plan)
                    continue
                record = dict(command=[*base,*targets],placement=ref(directory/'placed.json'))
                if name == 'cts':
                    with (root/'clock-stage.lock').open('a') as stage_lock:
                        fcntl.flock(stage_lock, fcntl.LOCK_EX)
                        stage, original = clock_placement_stage(root, request, hook)
                    record.update(command=[*base,'RUN_SCRIPT='+str(stage),'RUN_LOG_NAME_STEM=4_1_cts','run','do-4_cts'],
                                  nativeStage=original,stage=ref(stage),rowHook=ref(hook))
                if name == 'grt':
                    before_access_restart = None
                    hook_path = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
                    if full_capacity:
                        record['railHook'] = ref(hook_path)
                        record['capacityHook'] = conditions[side]['routingCapacity']
                        checked(record['capacityHook'])
                        hook_path = Path(__file__).with_name('m02_paired_full_capacity.tcl').resolve()
                    if full_capacity or (not sampled and pin_layer == 'met2' and threads == 4):
                        if not receipt.exists() or 'accessWriter' in read(receipt):
                            record['baseHook'] = ref(hook_path)
                            wrapper = 'm02_checkpoint_full_capacity.tcl' if full_capacity else 'm02_checkpoint_clock_control.tcl'
                            if clock_met2:
                                wrapper = 'm02_checkpoint_clock_met2.tcl'
                                record['clockRoutingHook'] = conditions[side]['clockRoutingHook']
                            hook_path = hook_path.with_name(wrapper)
                            record['accessWriter'] = ref(hook_path.with_name('m02_save_pin_access.tcl'))
                    # Stage-specific placement overrides must not leak into routing.
                    record.update(command=routing_command(base,targets,hook_path),
                                  supplyHook=ref(hook_path),clockDatabase=ref(results/'4_cts.odb'))
                    if 'accessWriter' in record:
                        native = Path(request['flowSource'])/'scripts/global_route.tcl'
                        if not receipt.exists() or 'accessInputs' in read(receipt):
                            record['accessInputs'] = dict(native=ref(native),constraints=ref(results/'4_cts.sdc'),
                                liberty=libraries['placedViews'][side]['liberty'],
                                executable=ref(Path(next(arg.split('=',1)[1] for arg in base if arg.startswith('OPENROAD_EXE=')))))
                            previous = read(receipt).get('accessRestart') if receipt.exists() else None
                            if not receipt.exists() or previous:
                                cross_policy = previous and previous.get('sourceCapacity') == 'default'
                                restart = None
                                if not cross_policy:
                                    restart = access_restart(directory,side,record,results,native,
                                                             required=previous['failure'] if previous else None)
                                if full_capacity and not sampled and not restart:
                                    restart = default_access_for_full_capacity(directory,side,record,results,native,
                                                         required=previous['failure'] if cross_policy else None)
                                if restart:
                                    before_access_restart = record.copy()
                                    record['accessRestart'] = restart
                                    record['command'] = resumed_routing_command(record['command'],checked(restart['stage']),native)
                                    record['resumeRules'] = ref(Path(__file__).with_name('m02_resume_global_route.mk').resolve())
                if name=='route':
                    record['globalRoute']=ref(results/'5_1_grt.odb')
                    record['routeGuides']=ref(results/'route.guide')
                if name in ('grt','route') and not receipt.exists():
                    previous, key = ('cts','clockDatabase') if name=='grt' else ('grt','globalRoute')
                    routing_constraints(directory,name,read(directory/(previous+'.json')),record[key],record.get('routeGuides'))
                if prepare_global_route and name=='grt':
                    routing_constraints(directory,name,read(directory/'cts.json'),record['clockDatabase'])
                    return record
                if name=='finish':
                    if side == 'research':
                        previous_cmd = read(receipt)['command'] if receipt.exists() else None
                        record['command'] = [*base,*research_stream_options(base,directory,previous_cmd),*targets]
                    record['routedDatabase']=ref(results/'5_2_route.odb')
                path = results/product
                reused=receipt.exists()
                if collect_finished and not reused:
                    raise ValueError('Native stage disappeared during collection: '+str(receipt))
                stage_attempt = nullcontext()
                if reused:
                    if name == 'grt':
                        recorded = read(receipt)['supplyReadback']
                        log = checked(recorded['log'])
                        record['supplyReadback'] = dict(counts=supply_counts(log,require_grid=True),log=ref(log))
                    if read(receipt) != dict(record,output=ref(path)):
                        raise ValueError('Stale stage: '+str(receipt))
                else:
                    if reuse_congestion and name == 'grt':
                        prior = prior_terminal_congestion(directory,side,record,before_access_restart)
                        if prior:
                            raise ValueError(f'{side} global routing stopped with GRT-0116 for these inputs; see {prior}')
                    log = next(directory/f'{name}-{i}.log' for i in range(1,10000) if not (directory/f'{name}-{i}.log').exists())
                    routing=name in ('grt','route')
                    if 'accessWriter' in record:
                        access_output = log.with_suffix('.pin-access.odb')
                        if access_output.exists():
                            raise ValueError('Pin access output already exists for a new attempt')
                        env = dict(env, M02_PIN_ACCESS_OUTPUT=str(access_output))
                    stage_attempt = run_native_stage(side,name,directory,record,env,log,stage_timeout or (6*3600 if routing else 1800),
                                                     idle_timeout=1800 if routing else None,pass_fds=locks)
                independent = branch == 'both' and not reused
                guard = collect_branch_execution_failure(side, failures) if independent else nullcontext()
                with guard, stage_attempt:
                    if not reused:
                        if not path.stat().st_size:
                            raise ValueError('Empty '+product)
                        if name == 'grt':
                            record['supplyReadback'] = dict(counts=supply_counts(log,require_grid=True),log=ref(log))
                    if pin_layer and name in ('grt','route'):
                        stage_log = directory/'work/logs'/variant/('5_1_grt.log' if name=='grt' else '5_2_route.log')
                        restart = record.get('accessRestart')
                        if not restart:
                            verify_pin_layer(stage_log,name,pin_layer)
                        if threads == 4:
                            executed = routing_log_lines(stage_log, routing_progress(stage_log), threads)
                            if restart and not full_capacity:
                                marker = 'M02_PIN_ACCESS_RESTORED '+Path(restart['database']['path']).name
                                if executed.count(marker) != 1 or any(line.startswith('pin_access ') for line in executed):
                                    raise ValueError('Expected exactly one restored default pin access pass')
                            if full_capacity and name=='grt':
                                verify_full_capacity(executed,restored=Path(restart['database']['path']).name if restart else None)
                                if clock_met2:
                                    checked(record['clockRoutingHook'])
                                    verify_clock_met2(executed)
                                checked(record['capacityHook'])
                                checked(record['railHook'])
                                checked(record['supplyHook'])
                            if not sampled:
                                verify_routing_handoff(executed, results, name, libraries['placedViews'][side]['liberty'],
                                                       database=checked(restart['database']) if restart else None)
                    if side=='official':
                        physical_db=results/'6_final.odb' if name=='finish' else path
                        verify_stage(record['command'],physical_db,directory/(name+'-cell-policy.json'),env)
                    if name == 'cts':
                        placement_sdc = checked(read(directory/'placed.json')['constraints'])
                        if placement_sdc != results/'3_place.sdc':
                            raise ValueError('Placement constraints belong to another branch or attempt')
                        verify_cts_constraints(placement_sdc, results/'4_cts.sdc')
                        audit = Path(__file__).with_name('m02_verify_clock_tree.tcl').resolve()
                        executable, = [v.split('=',1)[1] for v in base if v.startswith('OPENROAD_EXE=')]
                        readback = next(directory/f'check-clock-placement-{i}.log' for i in range(1,10000)
                                        if not (directory/f'check-clock-placement-{i}.log').exists())
                        run_stage([executable,'-no_init','-threads','1','-exit',str(audit)],
                                  dict(env,M02_CLOCK_DATABASE=str(path)),readback,90)
                        check_placed_rails(directory,path,side,executable,env)
                        counts = {key:int(value) for line in readback.read_text().splitlines()
                                  if line.startswith('M02_CLOCK_') for key,value in [line.split()]}
                        save(directory/'clock-readback.json',dict(database=ref(path),instances=counts['M02_CLOCK_INSTANCES'],
                             branches=counts['M02_CLOCK_BRANCHES'],loadPins=counts['M02_CLOCK_LOAD_PINS'],
                             verifier=ref(audit),constraints=ref(results/'4_cts.sdc'),log=ref(readback)))
                    if name == 'grt':
                        executable, = [v.split('=',1)[1] for v in base if v.startswith('OPENROAD_EXE=')]
                        guides = verify_guides(path,results/'route.guide',executable)
                        save(directory/'route-guide-readback.json',dict(database=ref(path),
                             constraints=ref(results/'5_1_grt.sdc'),**guides))
                    if name=='route':
                        executable, = [v.split('=',1)[1] for v in base if v.startswith('OPENROAD_EXE=')]
                        connectivity = verify_routed_database(path, executable)
                        save(directory/'route-connectivity.json',dict(database=ref(path),**connectivity))
                        work=directory/'work'
                        validate_route_drc(read(work/'logs'/variant/'5_2_route.json'))
                        antenna_report = work/'reports'/variant/'drt_antennas.log'
                        antenna_metrics = work/'logs'/variant/'5_2_route.json'
                        antenna = verify_route_antennas(path,antenna_metrics,antenna_report,executable)
                        save(directory/'route-antenna-readback.json',dict(database=ref(path),
                             metrics=ref(antenna_metrics),report=ref(antenna_report),**antenna))
                        if (work/'reports'/variant/'5_route_drc.rpt').stat().st_size:
                            raise ValueError('Detailed-routing markers remain')
                    if name=='finish':
                        executables = dict(arg.split('=',1) for arg in base if '=' in arg)
                        stream = verify_final_gds(results/'6_final.odb',results/'6_final.gds',
                                                  executables['OPENROAD_EXE'],executables['KLAYOUT_EXE'])
                        save(directory/'gds-readback.json',dict(database=ref(results/'6_final.odb'),gds=ref(results/'6_final.gds'),**stream))
                        supplies = verify_final_supplies(results/'6_final.odb',executables['OPENROAD_EXE'])
                        save(directory/'final-supplies.json',supplies)
                        native = inspect(directory/'work',variant)
                        save(directory/'native-finish.json',native)
                    if not reused:
                        save(receipt,dict(record,output=ref(path)))
                if side in failures:
                    failure_stages[side] = name
                elif name=='finish':
                    metrics[side]=record_branch_metrics(directory,libraries,side=side) if sampled else record_branch_metrics(directory,libraries)
            if failures and (name==through or len(failures)==len(contexts)):
                detail = ', '.join(f'{side} {failure_stages[side]} ({type(error).__name__})'
                                   for side,error in failures.items())
                raise RuntimeError(f'Paired run incomplete: {detail}') from next(iter(failures.values()))
            if name==through and (branch!='both' or through!='finish'):
                completed={s:ref(contexts[s][0]/(name+'.json')) for s in contexts if branch in ('both',s)}
                target = root/f'checkpoint-{branch}-{name}.json'
                record = dict(stage=name,branch=branch,libraries=libraries,completed=completed)
                save(target,record)
                if name=='cts' and pin_layer and not sampled and not full_capacity:
                    plans = {s:ref(contexts[s][0]/'planned-global-route.json') for s in completed}
                    save(root/f'planned-{branch}-routing.json',dict(checkpoint=ref(target),branches=plans))
                return
        policy_records={stage:ref(contexts['official'][0]/(stage+'-cell-policy.json')) for stage in ['placement',*(s[0] for s in STAGES)]}
        comparison = dict(pair=pair,libraries=libraries,metrics=metrics,qualified=False,officialUsePolicy=policy_records,
             nativeSeeds={side:ref(contexts[side][0]/'native-seeds.json') for side in contexts},
             branchPpa={side:ref(contexts[side][0]/'ppa.json') for side in contexts},
             resolvedConditions={side:ref(contexts[side][0]/'resolved-comparison-inputs.json') for side in contexts},
             scope='Diagnostic matched-flow measurements for the selected research library and operating domain.',
             native={side:ref(contexts[side][0]/'native-finish.json') for side in contexts},
             researchMinusOfficial={k:v-metrics['official'][k] for k,v in metrics['research'].items()})
        archive = root/'comparison.json'
        previous = read(archive) if collect_finished and archive.is_file() else None
        # A legacy fixed-pair receipt may gain supply evidence after both native databases pass.
        legacy = previous == comparison and not sampled
        comparison['finalSupplies'] = {side:ref(context[0]/'final-supplies.json')
                                       for side,context in contexts.items()}
        if previous is not None and previous != comparison and not legacy:
            raise ValueError('Archived comparison differs from revalidated native results')
        save(archive,comparison)
        return comparison


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pair',type=Path)
    parser.add_argument('--branch',choices=('both','research','official'),default='both',
                        help='Advance one side using the matched placement inputs and stage checks')
    parser.add_argument('--through',choices=[s[0] for s in STAGES],default='finish',
                        help='Stop after validating this physical checkpoint')
    parser.add_argument('--routing-progress',action='store_true',help='Read the latest global or detailed routing logs without waiting for stage locks')
    parser.add_argument('--via-in-pin-min-layer',choices=['met2'],
                        help='Resume verified clock trees in a separate paired routing directory')
    parser.add_argument('--collect-finished',action='store_true',
                        help='Wait for active branch writers and verify their finished outputs without launching implementation')
    parser.add_argument('--threads', type=int, choices=(1,4), default=1, help='Threads per routing branch. A full four-thread pair advances both branches concurrently.')
    parser.add_argument('--stage-timeout',type=int,metavar='SECONDS',help='Time limit per physical stage for both branches')
    parser.add_argument('--full-capacity',action='store_true',help='Use full met1–met5 routing capacity on both branches in a separate run')
    parser.add_argument('--prepare-global-route',action='store_true',
                        help='Print the verified native global-route command and inputs without starting the router')
    parser.add_argument('--clock-met2', action='store_true', help='Allow met2–met5 for clocks in an isolated full-capacity pair')
    args=parser.parse_args()
    if args.clock_met2 and not args.full_capacity:
        parser.error('--clock-met2 requires --full-capacity')
    if args.prepare_global_route and (args.branch=='both' or args.through!='grt' or not args.via_in_pin_min_layer
                                     or args.collect_finished or args.routing_progress or args.stage_timeout is not None):
        parser.error('--prepare-global-route requires one branch, --through grt and --via-in-pin-min-layer met2')
    if args.stage_timeout is not None and (args.stage_timeout <= 0 or args.collect_finished or args.routing_progress):
        parser.error('--stage-timeout requires stage execution and a positive limit')
    if args.threads == 4 and not args.via_in_pin_min_layer:
        parser.error('--threads 4 requires --via-in-pin-min-layer met2')
    if args.collect_finished and (args.routing_progress or args.branch != 'both' or args.through != 'finish'):
        parser.error('--collect-finished requires both branches through finish')
    if args.prepare_global_route:
        # Some upstream verification tools print diagnostics. Keep stdout machine-readable.
        from contextlib import redirect_stdout
        with redirect_stdout(sys.stderr):
            prepared = run_stages(args.pair.resolve(),args.branch,'grt',args.via_in_pin_min_layer,False,args.threads,
                                  full_capacity=args.full_capacity,clock_met2=args.clock_met2,prepare_global_route=True)
        print(json.dumps(prepared,indent=2))
    elif args.routing_progress:
        sides = ('official','research') if args.branch=='both' else (args.branch,)
        print(json.dumps({s:fixed_routing_progress(args.pair.resolve(),s,args.via_in_pin_min_layer,args.threads,args.full_capacity,args.clock_met2) for s in sides},indent=2))
    else:
        run_pair(args.pair.resolve(),args.branch,args.through,args.via_in_pin_min_layer,args.collect_finished,args.threads,stage_timeout=args.stage_timeout,full_capacity=args.full_capacity,clock_met2=args.clock_met2)
