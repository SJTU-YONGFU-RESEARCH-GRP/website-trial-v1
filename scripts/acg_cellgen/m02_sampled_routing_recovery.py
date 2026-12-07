"""Resume matched sampled Ibex implementations from existing clock trees through final GDS and PPA."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import argparse
import fcntl
import os
import hashlib
import json
import re
from tempfile import NamedTemporaryFile
import shlex
import subprocess
from pathlib import Path

from m02_architecture_doe import pair_directory

from m02_sampled_ibex_pairs import assigned_pairs, checked_shared_result, official_readback, read, ref, checked, save
from m02_finish_replayed_pair import (branch_lock, copy_checkpoint, research_stream_options, resolved_make_inputs, routing_progress, routing_log_lines,
                                      verify_run_conditions, ROUTE_ITERATION, STAGES)
from m02_ibex_finish_from_floorplan import run_stage
from m02_ibex_finish_evidence import verify_guides, verify_routed_database, verify_route_antennas, verify_final_gds, inspect, verify_native_seeds
from scan_ibex import validate_route_drc
from m02_compare_finished_coordinate import native_metrics, verify_final_supplies


def recovery_path(directory, threads, full_capacity=False, incremental_placement=False, free_sites=False, min_access_points=None):
    if min_access_points not in (None,2):
        raise ValueError('Unsupported minimum pin access count')
    policy_suffix = '-access2' if min_access_points else ''
    if threads not in (1,4):
        raise ValueError('Expected one or four matched route threads')
    name = 'routing-via-in-pin-met2' if threads==1 else 'routing-via-in-pin-met2-4threads'
    if full_capacity and threads!=4:
        raise ValueError("Full routing capacity recovery requires four threads")
    if full_capacity:
        name += "-full-capacity"
    if free_sites:
        if not (incremental_placement and full_capacity):
            raise ValueError('Free-site placement requires incremental placement and full routing capacity')
        suffix = '-new-buffers-powered' if free_sites == 'powered-buffers' else '-new-buffers' if free_sites == 'new-buffers' else '-scoped' if free_sites == 'global-source' else ''
        return directory/(name+'-incremental-placement-free-sites'+suffix+policy_suffix)
    return directory/((name+"-incremental-placement" if incremental_placement else name)+policy_suffix)


def recovery_settings(plan):
    threads, = plan['branches']['official']['effective']['NUM_CORES']
    free_sites = 'freeSiteWorkers' in plan
    if plan.get('freeSiteScope') == 'global':
        free_sites = 'global-source'
    if plan.get('repairCellSelection') == 'added-after-cts':
        free_sites = 'new-buffers'
    if 'primarySupplyHook' in plan:
        free_sites = 'powered-buffers'
    access = {'min_access_points':2} if 'minAccessPointsHook' in plan else {}
    return dict(**access,threads=int(threads), full_capacity='routingCapacityHook' in plan,
                incremental_placement='incrementalPlacementHook' in plan, free_sites=free_sites)


def combined_route_hooks(capacity, placement, *, global_placement):
    placement_command = f'source {{{placement}}}'
    if global_placement:
        # ORFS sources hooks inside a procedure. The subsequent placement callbacks run outside it.
        placement_command = f'uplevel #0 [list {placement_command}]'
    return f'source {{{capacity}}}\n{placement_command}\n'


def prepare(root, seed, threads=1, full_capacity=False, incremental_placement=False, free_sites=False, min_access_points=None):
    handoff, layout, pairs = assigned_pairs(root)
    pair, = [settings for row, settings in pairs if row['seed'] == seed]
    directory = pair_directory(root)/f'seed-{seed}'
    recovery = recovery_path(directory,threads,full_capacity,incremental_placement,free_sites,min_access_points)
    recovery.mkdir(exist_ok=True)
    with (recovery/'prepare.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return prepare_locked(handoff, layout, pair, directory, recovery, threads=threads,full_capacity=full_capacity,incremental_placement=incremental_placement,free_sites=free_sites,min_access_points=min_access_points)


def official_checkpoint_source(directory, pair, *, assignment_reader=None):
    shared = directory/'official-reuse.json'
    if shared.is_file():
        return checked_shared_result(directory, pair, assignment_reader=assignment_reader), dict(sharedOfficialReadback=ref(shared))
    receipts = list(directory.glob('official-attempt-*/official-readback.json'))
    if len(receipts)>1:
        raise ValueError('Ambiguous official attempt for routing recovery')
    receipt = receipts[0] if receipts else directory/'official-readback.json'
    previous = read(receipt)
    result = checked(previous['result'])
    if ((receipts and result != receipt.parent/'result.json') or result.parent.parent != directory
            or official_readback(result, pair) != previous):
        raise ValueError('Official attempt differs from assigned sample')
    legacy = directory/'official-readback.json'
    if legacy.exists() and read(legacy)!=previous:
        raise ValueError('Official attempt differs from assigned sample')
    return result, {}


def clock_tree_handoff(source, log, stage_output):
    """Check the files ORFS wrote before global routing starts."""
    native=source/'4_1_cts.odb'
    clock=source/'4_cts.odb'
    constraints=source/'4_cts.sdc'
    if checked(stage_output)!=clock or ref(native)['sha256']!=stage_output['sha256']:
        raise ValueError('CTS copy differs from the recorded database')
    lines=log.read_text().splitlines()
    commands=[f'write_db {native}',f'write_sdc -no_timestamp {constraints}']
    if [line for line in lines if line in commands]!=commands or not constraints.stat().st_size:
        raise ValueError('Native CTS did not write both checkpoint files')
    # ORFS records the leading twenty SHA-1 digits of its native database in the log.
    with native.open('rb') as stream:
        sha=hashlib.sha1()
        for block in iter(lambda:stream.read(1024*1024),b''):
            sha.update(block)
    summaries=[line.split() for line in lines if line.split()[:2]==['4_1_cts','.odb']]
    if len(summaries)!=1 or summaries[0][-1]!=sha.hexdigest()[:20]:
        raise ValueError('CTS database differs from the native log summary')
    return dict(nativeDatabase=ref(native),constraints=ref(constraints))


def prepare_locked(handoff, layout, pair, directory, recovery, *, verify_only=False, threads=1, full_capacity=False, incremental_placement=False, free_sites=False, min_access_points=None, assignment_reader=None):
    request = read(checked(pair['reference']))
    result, control = official_checkpoint_source(directory, pair, assignment_reader=assignment_reader)
    research = directory/'research'
    stage = read(research/'cts.json')
    settings = read(research/'pair-settings.json')
    if (any(settings.get(k) != v for k, v in pair.items()) or stage['source'] != ref(layout)
            or stage['pointId'] != handoff['point'] or stage['command'][-1] != 'cts'):
        raise ValueError('Research checkpoint differs from assigned sample')
    flow = Path(request['flowSource'])
    for name, digest in request['flowInventory'].items():
        if any(ref(parent/name)['sha256'] != digest for parent in (flow, result.parent/'flow')):
            raise ValueError('Frozen flow differs: '+name)
    base = [str(checked(request['makeExecutable'])), '--no-print-directory', '-C', str(flow), '-f', 'Makefile']
    if stage['command'][:len(base)] != base:
        raise ValueError('Research command uses a different flow')
    official = dict(request['makeVariables'], FLOW_VARIANT='scan', SKIP_DETAILED_ROUTE='0')
    official.update({k: str(checked(v)) for k, v in pair['hooks'].items()})
    official.update({k: str(pair['seed']) for k in ('GPL_RANDOM_SEED','GRT_SEED','OR_SEED')})
    research_args = dict(arg.split('=',1) for arg in stage['command'][len(base):-1])
    report = dict(point=handoff['point'], seed=pair['seed'], reference=pair['reference'],
                  researchStage=ref(research/'cts.json'), officialResult=ref(result), branches={}, **control)
    synthesis = read(checked(read(layout)['source']))
    inputs = read(checked(synthesis['inputs']))
    research_views = {key:[str(checked(inputs['views'][view]))] for key,view in
                      [('LIB_FILES','liberty'),('SC_LEF','lef'),('GDS_FILES','commonGds')]}
    libs = {'research': inputs['resolved']['LIB_FILES'],
            'official': read(result)['provenance']['resolvedConfig']['LIB_FILES']}
    common = ('VIA_IN_PIN_MIN_LAYER','VIA_IN_PIN_MAX_LAYER','MIN_ROUTING_LAYER','MAX_ROUTING_LAYER',
              'OPENROAD_EXE','NUM_CORES','GRT_SEED')
    if full_capacity:
        hook=Path(__file__).with_name('m02_full_routing_capacity.tcl').resolve(strict=True)
        report['routingCapacityHook']=ref(hook)
    if incremental_placement:
        placement=Path(__file__).with_name('m02_incremental_route_placement.tcl').resolve(strict=True)
        if free_sites:
            placement = placement.with_name('m02_route_free_sites.tcl')
            report['freeSiteWorkers'] = [ref(placement.with_name(name)) for name in
                                         ('m02_route_site_moves.py','m02_place_repair_buffers.py')]
            if free_sites in ('new-buffers','powered-buffers'):
                report['freeSiteWorkers'] = [ref(placement),ref(placement.with_name('m02_route_buffer_moves.py')),
                                             ref(placement.with_name('m02_place_repair_buffers.py'))]
                placement = placement.with_name('m02_route_new_buffers.tcl')
                report['repairCellSelection'] = 'added-after-cts'
        report['incrementalPlacementHook']=ref(placement)
        if full_capacity:
            scoped = free_sites in ('global-source','new-buffers','powered-buffers')
            if scoped:
                report['freeSiteScope'] = 'global'
            script = combined_route_hooks(hook, placement, global_placement=scoped)
            hook=recovery/'route-hooks.tcl'
            if not verify_only and not hook.exists():
                hook.write_text(script)
            if hook.read_text()!=script:
                raise ValueError('Combined routing hooks differ')
        else:
            hook=placement
    if min_access_points:
        policy = Path(__file__).with_name('m02_min_access_points.tcl').resolve(strict=True)
        report['minAccessPointsHook'] = ref(policy)
        if full_capacity or incremental_placement:
            contents = (script if full_capacity and incremental_placement else f'source {{{hook}}}\n') + f'source {{{policy}}}\n'
            hook = recovery/'access-route-hooks.tcl'
            if not verify_only and not hook.exists():
                hook.write_text(contents)
            if hook.read_text()!=contents:
                raise ValueError('Minimum access policy hook differs')
        else:
            hook = policy
        common += ('PRE_DETAIL_ROUTE_TCL',)
    if full_capacity or incremental_placement or min_access_points:
        common+=('PRE_GLOBAL_ROUTE_TCL',)
    if free_sites == 'powered-buffers':
        supply = Path(__file__).with_name('m02_route_supply_completion.tcl').resolve(strict=True)
        report['primarySupplyHook'] = ref(supply)
        common += ('POST_GLOBAL_ROUTE_TCL',)
    saved_plan = recovery/'prepared.json'
    prior = read(saved_plan)['branches'] if saved_plan.is_file() else {}
    for side, origin, args in [('official',result.parent,official),('research',research,research_args)]:
        variant = Path(request['platform'])/request['designNickname']/args['FLOW_VARIANT']
        branch = recovery/side
        work = branch/'work'
        for category in ('results','reports','logs','objects'):
            if not verify_only:
                (work/category/variant).mkdir(parents=True,exist_ok=True)
        source = origin/'work/results'/variant
        from m02_finish_replayed_pair import verify_cts_constraints
        verify_cts_constraints(source/'3_place.sdc',source/'4_cts.sdc')
        logdir = origin/'work/logs'/variant
        routing_input = {}
        native_cts=(source/'4_1_cts.odb').is_file() and (logdir/'4_1_cts.log').is_file()
        cts_source = side=='research' and ('clockTreeHandoff' in prior.get(side,{})
                                            or (side not in prior and native_cts))
        if cts_source:
            log = logdir/'4_1_cts.log'
            routing_input['clockTreeHandoff'] = clock_tree_handoff(source,log,stage['output'])
        else:
            log = next(path for path in (logdir/'5_1_grt.log',logdir/'5_1_grt.tmp.log') if path.exists())
            lines = log.read_text().splitlines()
            if side=='research' and ('routingInputPrefix' in prior.get(side,{}) or
                                     (side not in prior and log.name.endswith('.tmp.log'))):
                end = 'read_sdc '+str(source/'4_cts.sdc')
                if end not in lines:
                    raise ValueError('Original routing has not loaded the CTS constraints')
                prefix = ('\n'.join(lines[:lines.index(end)+1])+'\n').encode()
                routing_input['routingInputPrefix'] = dict(directory=str(logdir),bytes=len(prefix),
                                                           sha256=hashlib.sha256(prefix).hexdigest())
                log = logdir/'4_1_cts.log'
        if side == 'research' and checked(stage['output']) != source/'4_cts.odb':
            raise ValueError('Unexpected research clock database')
        for name, prefix in [('4_cts.odb','read_db -hier '),('4_cts.sdc','read_sdc ')]:
            if not cts_source and prefix+str(source/name) not in lines:
                raise ValueError('Prior routing log does not bind '+name)
            dest = work/'results'/variant/name
            if verify_only:
                if ref(dest)['sha256'] != ref(source/name)['sha256']:
                    raise ValueError('Archived CTS checkpoint differs')
            else:
                copy_checkpoint(source/name,dest)
        if 'primarySupplyHook' in report:
            if args.get('POST_GLOBAL_ROUTE_TCL'):
                raise ValueError('Existing post-route hook would be displaced')
            args['POST_GLOBAL_ROUTE_TCL'] = str(supply)
        original_cores = args['NUM_CORES']
        args.update(WORK_HOME=str(work), VIA_IN_PIN_MIN_LAYER='met2', NUM_CORES=str(threads))
        if min_access_points:
            if args.get('PRE_DETAIL_ROUTE_TCL'):
                raise ValueError('Existing detailed-route hook would be displaced')
            args['PRE_DETAIL_ROUTE_TCL'] = str(policy)
            routing_input.update(minAccessPoints=min_access_points,fullCapacity=full_capacity)
        if full_capacity or incremental_placement or min_access_points:
            if args.get('PRE_GLOBAL_ROUTE_TCL'):
                raise ValueError('Existing global-route hook would be displaced')
            args['PRE_GLOBAL_ROUTE_TCL']=str(hook)
        cmd = [*base, *(f'{k}={v}' for k,v in sorted(args.items()))]
        verify_run_conditions(cmd,pair)
        if side=='research' and resolved_make_inputs(cmd,tuple(research_views))!=research_views:
            raise ValueError('Research routing does not use the admitted library views')
        values = resolved_make_inputs(cmd,(*common,'LIB_FILES','RESULTS_DIR'))
        if 'primarySupplyHook' in report and values['POST_GLOBAL_ROUTE_TCL'] != [str(supply)]:
            raise ValueError('Missing primary supply completion hook')
        if min_access_points and values['PRE_DETAIL_ROUTE_TCL']!=[str(policy)]:
            raise ValueError('Detailed-route access policy was not selected')
        if (full_capacity or incremental_placement or min_access_points) and values['PRE_GLOBAL_ROUTE_TCL']!=[str(hook)]:
            raise ValueError('Routing capacity hook was not selected')
        if (values['NUM_CORES'] != [str(threads)] or values['VIA_IN_PIN_MIN_LAYER'] != ['met2'] or values['LIB_FILES'] != libs[side]
                or values['RESULTS_DIR'] != [str(work/'results'/variant)]):
            raise ValueError('Effective routing configuration differs: '+side)
        if incremental_placement:
            routing_input.update(incrementalPlacement=True,fullCapacity=full_capacity)
            if free_sites:
                routing_input['freeSites']=True
        cmd.append('do-5_1_grt')
        dry = subprocess.run([*cmd,'-n'],check=True,capture_output=True,text=True,timeout=60)
        if not any(line.endswith('/flow.sh 5_1_grt global_route') for line in dry.stdout.splitlines()):
            raise ValueError('Make did not select native global routing')
        report['branches'][side] = dict(command=cmd, effective=values, originalCoreCount=original_cores, originalLog=ref(log),
            database=ref(source/'4_cts.odb'), constraints=ref(source/'4_cts.sdc'), **routing_input)
    a,b = report['branches'].values()
    for key in common:
        if a['effective'][key] != b['effective'][key]:
            raise ValueError('Different effective routing setting: '+key)
    if a['constraints']['sha256'] != b['constraints']['sha256']:
        raise ValueError('Different clock constraints at route restart')
    if verify_only:
        if read(recovery/'prepared.json')!=report:
            raise ValueError('Prepared recovery differs from native assignment')
    else:
        if saved_plan.is_file() and read(saved_plan)!=report:
            raise ValueError('Existing routing recovery belongs to different inputs')
        if not saved_plan.is_file():
            save(saved_plan,report)
    return report


def verified_log_lines(log, progress, config):
    threads, = config['effective']['NUM_CORES']
    return routing_log_lines(log, progress, threads)


def checked_staged_input(path, original, error):
    checked(original)
    staged = ref(path)
    if staged['sha256'] != original['sha256']:
        raise ValueError(error)
    return staged


def pin_access_command(config):
    command = 'pin_access -via_in_pin_bottom_layer met2'
    if config.get('minAccessPoints'):
        command += ' -min_access_points '+str(config['minAccessPoints'])
    return command


def routing_entry(branch, attempt, config, progress=None):
    """Read a stable log prefix from this branch and authenticate its loaded CTS files."""
    if attempt.parent != branch:
        raise ValueError('Routing attempt belongs to another branch')
    if progress is None:
        progress = routing_progress(attempt/'run.log')
    lines = verified_log_lines(attempt/'run.log',progress,config)
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    results = attempt/'work/results'/variant
    expected = []
    staged = {}
    for key,name,command in [('database','4_cts.odb','read_db -hier'),('constraints','4_cts.sdc','read_sdc')]:
        staged[key] = checked_staged_input(results/name, config[key], 'Staged clock input differs: '+key)
        expected.append(command+' '+str(results/name))
    if config.get('incrementalPlacement'):
        if config.get('freeSites') and lines.count('M02_ROUTE_FREE_SITES_ENABLED')!=1:
            raise ValueError('Free-site placement hook not enabled')
        if lines.count('M02_INCREMENTAL_ROUTE_PLACEMENT_ENABLED')!=1:
            raise ValueError('Native router did not enable incremental placement')
    access = pin_access_command(config)
    if config.get('fullCapacity','PRE_GLOBAL_ROUTE_TCL' in config['effective']):
        command='set_global_routing_layer_adjustment '+config['effective']['MIN_ROUTING_LAYER'][0]+'-'+config['effective']['MAX_ROUTING_LAYER'][0]+' 0.0'
        if lines.count(command)!=1 or lines.index(command)>lines.index(access):
            raise ValueError('Native router did not apply full capacity before pin access')
    expected.append(access)
    observed = [line for line in lines if line.split()[:1] in (['read_db'],['read_sdc'],['pin_access'])]
    if observed != expected or not progress.get('pinAccessStarted'):
        raise ValueError('Native routing has not confirmed the prepared inputs and met2 policy')
    return dict(staged=staged,executed=observed,progress=progress)


def first_routing_resources(lines):
    """Read the initial GRT resource inventory, before incremental repair changes the design."""
    header='[INFO GRT-0053] Routing resources analysis:'
    rows = iter(lines)
    if header not in rows:
        return None
    layers={}
    for line in rows:
        match=re.fullmatch(r'(li1|met[1-5])\s+(?:Horizontal|Vertical)\s+(\d+)\s+(\d+)\s+[\d.]+%',line)
        if match:
            original,available=map(int,match.groups()[1:])
            if match[1] in layers or available>original:
                raise ValueError('Inconsistent native routing resources')
            layers[match[1]]=dict(original=original,available=available)
        elif layers:
            if set(layers)!={'li1','met1','met2','met3','met4','met5'}:
                raise ValueError('Incomplete SKY130HD routing resource table')
            return layers
    return None


def design_repair_progress(lines):
    """Read the first post-global-route electrical repair from a verified log prefix."""
    start = next((i for i,line in enumerate(lines) if line.startswith('repair_design ')), None)
    if start is None:
        return None
    routed = [line for line in lines[:start] if line.startswith('[INFO GRT-0014] Routed nets: ')]
    if not routed:
        raise ValueError('Design repair lacks first global-route net count')
    result = dict(initialRoutedNets=int(routed[-1].split()[-1]), stage='repair-design')
    tracking_placement = False
    for index,line in enumerate(lines[start+1:],start+1):
        if result['stage']=='legalizing-repaired-design':
            if line.split()==['Iteration','|','Violations','|','Cells','|','Sites']:
                tracking_placement = True
                first = None
                phase = 1
                best = None
                continue
            if tracking_placement:
                row = re.fullmatch(r'\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*',line)
                if row:
                    iteration,violations,cells,sites = map(int,row.groups())
                    values = dict(iteration=iteration,violations=violations,illegalCells=cells,illegalSites=sites)
                    if first is None:
                        if iteration!=0: raise ValueError('Missing initial legalization iteration')
                        first = values
                    elif iteration<=result['legalization']['latest']['iteration']:
                        raise ValueError('Legalization iteration order changed')
                    if best is None or (cells, sites) < (best['illegalCells'], best['illegalSites']):
                        best = values
                    result['legalization'] = dict(initial=first,latest=values,bestPlacement=best,
                                                  latestPhase=phase)
                elif match := re.fullmatch(r'Negotiation phase (\d+): isolation point active, \d+ iterations\.',line):
                    next_phase = int(match[1])
                    if first is None or next_phase != phase + 1:
                        raise ValueError('Unexpected legalization negotiation phase')
                    phase = next_phase
                elif line.strip() and set(line.strip())!={'-'}:
                    tracking_placement = False
        if line == 'Repair setup and hold violations...':
            result.update(post_timing_progress(lines[index+1:]))
            break
        violation=re.fullmatch(r'\[INFO RSZ-\d+\] Found (\d+) (capacitance|slew|fanout) violations\.',line)
        if violation:
            result.setdefault('reportedViolations',{})[violation[2]]=int(violation[1])
        buffers=re.fullmatch(r'\[INFO RSZ-0038\] Inserted (\d+) buffers in (\d+) nets\.',line)
        if buffers:
            result.update(insertedBuffers=int(buffers[1]),bufferedNets=int(buffers[2]))
        if line=='global_route -start_incremental':
            result['stage']='incremental-routing-started'
        elif line=='log_cmd detailed_placement' or line=='detailed_placement':
            result['stage']='legalizing-repaired-design'
        elif line.startswith('global_route -end_incremental '):
            result['stage']='rerouting-repaired-design'
    return result


def placement_checkpoints(lines, free_sites=False):
    """Associate each completed legalization with the repair that requested it."""
    phases = {}
    phase = None
    moves = set()
    for line in lines:
        if line.startswith('repair_design '):
            phase = 'design'
        elif line == 'Repair setup and hold violations...':
            phase = 'timing'
        elif line in ('detailed_placement', 'log_cmd detailed_placement') and phase:
            if phase in phases:
                raise ValueError('Duplicate incremental placement for '+phase)
            phases[phase] = 'started'
        elif free_sites and phase and line.startswith('M02_ROUTE_SITE_MOVES '):
            if phases.get(phase)!='started' or phase in moves or not re.fullmatch(r'M02_ROUTE_SITE_MOVES (?:[0-9]+|native)',line):
                raise ValueError('Invalid free-site placement record')
            moves.add(phase)
        elif line == 'M02_INCREMENTAL_ROUTE_PLACEMENT_LEGAL':
            if phases.get(phase) != 'started' or (free_sites and phase not in moves):
                raise ValueError('Unexpected incremental placement completion')
            phases[phase] = 'verified'
        elif line.startswith('global_route -end_incremental ') and phase:
            if phases.get(phase) != 'verified':
                raise ValueError('Incremental routing resumed without verified '+phase+' placement')
            phase = None
    return phases


def post_timing_progress(lines):
    """Track subsequent native commands without mixing timing or antenna counts into design repair."""
    result = dict(stage='timing-repair-started')
    stages = {'detailed_placement':'legalizing-after-timing-repair',
              'check_placement -verbose':'checking-timing-placement',
              'Repair antennas...':'repairing-antennas',
              'Estimate parasitics...':'estimating-final-global-parasitics',
              'Report metrics stage 5, global route...':'reporting-global-route'}
    for line in lines:
        if line in stages:
            result['stage'] = stages[line]
        elif line.startswith('global_route -end_incremental '):
            report = Path(line.split()[-1]).name
            if report=='congestion_post_repair_timing.rpt':
                result['stage']='rerouting-after-timing-repair'
            elif report=='congestion_post_recover_power.rpt':
                result['stage']='rerouting-after-power-recovery'
        elif result['stage']=='repairing-antennas':
            counts = re.fullmatch(r'\[INFO GRT-0012\] Found (\d+) antenna violations\.',line)
            if counts:
                result.setdefault('antennaViolationCounts',[]).append(int(counts[1]))
    return result


def congestion_snapshots(directory, *, archive=None, track_locations=False, include_hotspots=False, final_only=False, since_ns=None, archived_reports=None):
    snapshots = []
    positions = {}
    reports = (directory.glob('congestion.rpt' if final_only else 'congestion*.rpt') if archived_reports is None
               else (directory/name for name in archived_reports))
    for report in sorted(reports):
        if not re.fullmatch(r'congestion(?:-\d+)?\.rpt',report.name):
            continue
        source = report if archived_reports is None else archived_reports[report.name]
        with source.open('rb') as stream:
            stat=os.fstat(stream.fileno())
            if since_ns is not None and stat.st_mtime_ns < since_ns:
                continue
            data=stream.read()
            end=os.fstat(stream.fileno())
        if (stat.st_mtime_ns,stat.st_size)!=(end.st_mtime_ns,len(data)) or not data.endswith(b'\n'):
            continue
        records=data.decode().splitlines()
        if len(records)%4:
            continue
        directions={}
        marker_boxes=set()
        sites=set()
        one_track_short=Counter()
        hotspots={}
        report_layers=Counter()
        for i in range(0,len(records),4):
            direction=re.fullmatch(r'violation type: (Horizontal|Vertical) congestion',records[i])
            values=re.fullmatch(r'\s*comment: capacity:(\d+) usage:(\d+) congestion:(\d+)',records[i+2])
            if not direction or not values or not records[i+1].strip().startswith('srcs:') or not records[i+3].strip().startswith('bbox = '):
                raise ValueError('Unrecognized native congestion marker')
            bbox = re.fullmatch(r'\s*bbox = \(([-\d.]+), ([-\d.]+)\) - \(([-\d.]+), ([-\d.]+)\) on Layer \S+',records[i+3])
            if not bbox:
                raise ValueError('Unrecognized congestion marker coordinates')
            x1,y1,x2,y2=map(float,bbox.groups())
            if not x1<x2 or not y1<y2:
                raise ValueError('Congestion marker has no area')
            marker_boxes.add((x1,y1,x2,y2))
            capacity,usage,overflow=map(int,values.groups())
            if usage-capacity!=overflow or overflow<=0:
                raise ValueError('Congestion marker demand differs from declared overflow')
            if include_hotspots:
                # Bin marker centers in 100-micron squares. Preserve unspecified native layers.
                tile = (int(((x1+x2)/2)//100)*100,int(((y1+y2)/2)//100)*100)
                counts = hotspots.setdefault(tile, Counter())
                counts['markers'] += 1
                counts['capacity'] += capacity
                counts['usage'] += usage
                counts[direction[1]] += overflow
                counts['totalOverflow'] += overflow
                report_layers[records[i+3].rsplit(' ',1)[-1]] += 1
            if track_locations:
                sites.add((direction[1],x1,y1,x2,y2))
                if overflow==1:
                    one_track_short[direction[1]]+=1
            group=directions.setdefault(direction[1],dict(markers=0,totalOverflow=0,maximumOverflow=0))
            group['markers']+=1
            group['totalOverflow']+=overflow
            group['maximumOverflow']=max(group['maximumOverflow'],overflow)
        digest=hashlib.sha256(data).hexdigest()
        item=dict(name=report.name,sha256=digest,directions=directions)
        if include_hotspots:
            ranked = sorted(hotspots.items(),key=lambda item:(-item[1]['totalOverflow'],item[0]))
            item['hotspots'] = dict(tileSizeMicrons=100,reportedLayers=dict(report_layers),topTiles=[
                dict(lowerLeftMicrons=list(tile),**counts) for tile,counts in ranked[:5]])
        if marker_boxes:
            item['location'] = dict(uniqueBoxes=len(marker_boxes),
                                    boundsMicrons=[min(box[0] for box in marker_boxes),min(box[1] for box in marker_boxes),
                                                   max(box[2] for box in marker_boxes),max(box[3] for box in marker_boxes)])
        if track_locations and report.stem.startswith('congestion-'):
            positions[int(report.stem.split('-')[1])]=sites
            item['oneTrackShort']=dict(one_track_short)
        if archive:
            target=archive/digest
            target.parent.mkdir(exist_ok=True)
            with NamedTemporaryFile(dir=target.parent) as tmp:
                tmp.write(data); tmp.flush()
                try:
                    os.link(tmp.name,target)
                except FileExistsError:
                    pass
            item['snapshot']=ref(target)
            if item['snapshot']['sha256']!=digest:
                raise ValueError('Archived congestion markers differ')
        snapshots.append(item)
    iterations=sorted(positions)
    overlap={}
    if iterations:
        last=positions[iterations[-1]]
        overlap=dict(iterations=iterations,lastLocations=len(last),
                     locationsInEveryReport=len(set.intersection(*positions.values())))
        if len(iterations)>1:
            overlap['lastAlsoInPrevious']=len(last & positions[iterations[-2]])
    return snapshots,overlap


def congestion_progress(branch, attempt, config, progress, *, archive=False):
    lines = verified_log_lines(attempt/'run.log',progress,config)
    commands = [shlex.split(line) for line in lines if line.startswith('global_route -congestion_report_file ')]
    if not commands or not any(line.startswith('[INFO GRT-0102]') for line in lines):
        return None
    command, = commands
    start=next(i for i,line in enumerate(lines) if line.startswith('global_route -congestion_report_file '))
    stop=next((i for i in range(start+1,len(lines)) if lines[i].startswith('global_route ')),len(lines))
    lines=lines[start:stop]
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    base = attempt/'work/reports'/variant/'congestion.rpt'
    if command[command.index('-congestion_report_file')+1]!=str(base):
        raise ValueError('Congestion report directory differs from native command')
    rounds = []
    for line in lines:
        match = re.fullmatch(r'\[INFO GRT-0102\] Start extra iteration (\d+)/(\d+)',line)
        if match:
            current,limit = map(int,match.groups())
            if current==1:
                rounds.append(dict(iteration=0,limit=limit))
            if not rounds or current!=rounds[-1]['iteration']+1 or limit!=rounds[-1]['limit'] or current>limit:
                raise ValueError('Unexpected congestion iteration sequence')
            rounds[-1]['iteration']=current
    snapshots,_=congestion_snapshots(base.parent,archive=attempt/'congestion-snapshots' if archive else None)
    result=dict(rounds=rounds,reports=snapshots)
    layers={}
    for line in lines:
        match=re.fullmatch(r'(li1|met[1-5]|Total)\s+(\d+)\s+(\d+)\s+[\d.]+%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)',line)
        if not match:
            continue
        values=dict(zip(('resource','demand','maxHorizontal','maxVertical','overflow'),map(int,match.groups()[1:])))
        if match[1]=='Total':
            if set(layers)!={'li1','met1','met2','met3','met4','met5'} or any(
                    sum(layer[key] for layer in layers.values())!=values[key] for key in ('resource','demand','overflow')):
                raise ValueError('Layer congestion totals differ from native routing report')
            result.update(layers=layers,total=values)
            layers={}
        else:
            layers[match[1]]=values
    return result


def inspect_pair(recovery, report):
    entries = {}
    for side,config in report['branches'].items():
        branch = recovery/side
        shared = None
        if side=='official' and (branch/'shared-finish.json').is_file():
            shared, _ = shared_official_finish(recovery,report)
            branch = checked(shared['finish']).parent
            config = read(checked(shared['sourcePlan']))['branches']['official']
            route = read(branch/'global-route.json')
            latest = checked(route['log']).parent
        else:
            attempts = [p for p in branch.glob('attempt-*') if p.name.removeprefix('attempt-').isdecimal()]
            if not attempts:
                raise ValueError('No global-route attempt: '+side)
            latest = max(attempts,key=lambda p:int(p.name.removeprefix('attempt-')))
        entries[side] = routing_entry(branch,latest,config)
        if shared:
            entries[side]['sharedFinish'] = shared
        progress=entries[side]['progress']
        lines=verified_log_lines(latest/'run.log',progress,config)
        repair=design_repair_progress(lines)
        if config.get('incrementalPlacement'):
            entries[side]['placementChecks'] = placement_checkpoints(lines,config.get('freeSites',False))
        if repair:
            entries[side]['designRepair']=repair
        layers=first_routing_resources(lines)
        if layers:
            entries[side]['routingResources']=layers
        congestion=congestion_progress(branch,latest,config,progress,archive=shared is None)
        if congestion:
            entries[side]['congestion']=congestion
    with (recovery/'inspect.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        save(recovery/'native-route-entry.json',dict(plan=ref(recovery/'prepared.json'),branches=entries))


def finished_route(plan_path, side, attempt, command, timeout):
    report = read(plan_path)
    config = report['branches'][side]
    directory = plan_path.parent/side
    entry = routing_entry(directory,attempt,config)
    if not entry['progress']['pinAccessComplete']:
        raise ValueError('No native pin access completion')
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(directory/'work/results')
    results = attempt/'work/results'/variant
    expected = [f'WORK_HOME={attempt}/work' if arg.startswith('WORK_HOME=') else arg for arg in config['command']]
    if command != expected:
        raise ValueError('Completed route used another attempt or configuration')
    log = attempt/'run.log'
    lines = log.read_text().splitlines()
    if f"set_global_routing_random -seed {report['seed']}" not in lines:
        raise ValueError('Missing executed routing seed')
    if config.get('incrementalPlacement') and placement_checkpoints(lines,config.get('freeSites',False)) != {'design':'verified','timing':'verified'}:
        raise ValueError('Expected verified incremental placement after design and timing repairs')
    database,guide = results/'5_1_grt.odb',results/'route.guide'
    extra = {}
    if 'primarySupplyHook' in report:
        checked(report['primarySupplyHook'])
        records = [line.split() for line in lines if line.startswith('M02_PRIMARY_SUPPLIES ')]
        if len(records)!=1 or len(records[0])!=3:
            raise ValueError('Missing primary supply completion receipt')
        total, repaired = map(int,records[0][1:])
        if not 0 <= repaired <= total or total==0:
            raise ValueError('Invalid primary supply completion counts')
        extra['primarySupplies'] = dict(checked=total,connected=repaired)
    guides = verify_guides(database,guide,config['effective']['OPENROAD_EXE'][0])
    return dict(plan=ref(plan_path),side=side,command=command,timeoutSeconds=timeout,
                database=ref(database),guide=ref(guide),constraints=ref(results/'5_1_grt.sdc'),
                guideReadback=guides,log=ref(log),**extra)


def compare_original_guides(directory, config, record):
    """Compare the realized geometry to the same seed's original global-routing checkpoint."""
    source = checked(config['database']).parent
    original = source/'5_1_grt.odb'
    if not original.is_file():
        return
    guide = source/'route.guide'
    old_guides = verify_guides(original,guide,config['effective']['OPENROAD_EXE'][0])
    files = {}
    for key,path in [('database',original),('guide',guide),('constraints',source/'5_1_grt.sdc')]:
        previous = ref(path)
        current = ref(checked(record[key]))
        files[key] = dict(original=previous,recovered=current,identical=previous['sha256']==current['sha256'])
    routing_log = config['originalLog']
    if 'routingInputPrefix' in config or 'clockTreeHandoff' in config:
        original_log = checked(config['originalLog']).parent/'5_1_grt.log'
        if not original_log.is_file():
            return
        routing_log = ref(original_log)
    save(directory/'global-route-baseline.json',dict(recovery=ref(directory/'global-route.json'),
         originalRoutingLog=routing_log,files=files,originalGuides=old_guides,
         recoveredGuides=record['guideReadback']))


def runtime_environment(plan):
    official = checked(plan['officialResult']).parent
    python = checked(read(checked(plan['reference']))['pythonExecutable'])
    if (official/'locked-bin/python3').resolve() != python.resolve():
        raise ValueError('Runtime differs from reference')
    return dict(os.environ,PATH=str(official/'locked-bin')+os.pathsep+os.environ['PATH'])


def run_routing(recovery, side, timeout):
    """Run native global routing, preserving each attempt and rechecking completed output."""
    with branch_lock(recovery,side) as locks:
        plan_path = recovery/'prepared.json'
        plan = read(plan_path)
        config = plan['branches'][side]
        directory = recovery/side
        receipt = directory/'global-route.json'
        if receipt.exists():
            previous = read(receipt)
            if previous['plan'] != ref(plan_path):
                raise ValueError('Saved routing used a different prepared pair')
            attempt = checked(previous['log']).parent
            current = finished_route(plan_path,side,attempt,previous['command'],previous['timeoutSeconds'])
            if current != previous:
                raise ValueError('Saved global route differs from native evidence')
            compare_original_guides(directory,config,current)
            return previous
        attempt = next(directory/f'attempt-{n}' for n in range(1,100000)
                       if not (directory/f'attempt-{n}').exists())
        work = attempt/'work'
        variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(directory/'work/results')
        results = work/'results'/variant
        results.mkdir(parents=True)
        for key,name in [('database','4_cts.odb'),('constraints','4_cts.sdc')]:
            copy_checkpoint(checked(config[key]), results/name)
        command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command']]
        env = runtime_environment(plan)
        log = attempt/'run.log'
        record = dict(plan=ref(plan_path),side=side,command=command,timeoutSeconds=timeout)
        try:
            run_stage(command,env,log,timeout,pass_fds=locks)
            record = finished_route(plan_path,side,attempt,command,timeout)
        except (subprocess.SubprocessError,OSError,ValueError) as exc:
            record.update(status='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'failed',
                          error=type(exc).__name__)
            if log.exists():
                record.update(log=ref(log),progress=routing_progress(log))
                lines = log.read_text(errors='replace').splitlines()
                record['loadedPreparedInputs'] = (f'read_db -hier {results}/4_cts.odb' in lines
                                                   and f'read_sdc {results}/4_cts.sdc' in lines)
                record['observedMet2'] = pin_access_command(config) in lines
            save(attempt/'outcome.json',record)
            raise
        save(receipt,record)
        compare_original_guides(directory,config,record)
        return record


def detail_entry(lines, results, seed, min_access_points=None):
    calls = [line.split() for line in lines if line.split()[:1] in (['read_db'],['read_sdc'],['detailed_route'])]
    expected = [['read_db','-hier',str(results/'5_1_grt.odb')],['read_sdc',str(results/'5_1_grt.sdc')]]
    if calls[:2] != expected or len(calls)<3:
        raise ValueError('Detailed router did not load its global checkpoint')
    commands = calls[2:]
    for command in commands:
        if command[0]!='detailed_route':
            raise ValueError('Detailed router reloaded unexpected inputs')
        values = [command[i+1:i+2] for i,arg in enumerate(command) if arg=='-min_access_points']
        if values != ([[str(min_access_points)]] if min_access_points else []):
            raise ValueError('Executed detailed routing differs: -min_access_points')
        for key,value in [('-or_seed',str(seed)),('-via_in_pin_bottom_layer','met2'),
                          ('-output_maze',str(results/'maze.log'))]:
            if command.count(key)!=1 or command[command.index(key)+1:][:1]!=[value]:
                raise ValueError('Executed detailed routing differs: '+key)
    return commands


def detail_marker_summary(lines, attempt, variant, *, allow_partial=False, before_iteration=None, saved_iterations=None):
    """Summarize the newest complete interval report from a single native route pass."""
    base = attempt/'work/reports'/variant/'5_route_drc.rpt'
    calls = [i for i,line in enumerate(lines) if line.startswith('detailed_route ')]
    # A second pass can reuse report names, so their iteration numbers are ambiguous.
    if len(calls) != 1:
        return None
    # Antenna repair can start a new router pass inside the same Tcl command.
    # The interval report filenames carry no pass identifier.
    if lines[calls[0]+1:].count('[INFO DRT-0165] Start pin access.') > 1:
        return None
    command = shlex.split(lines[calls[0]])
    if '-output_drc' not in command or command[command.index('-output_drc')+1:][:1] != [str(base)]:
        return None
    completed = {}
    iteration = None
    for line in lines[calls[0]+1:]:
        start = ROUTE_ITERATION.fullmatch(line)
        if line.startswith('[INFO DRT-0195]'):
            iteration = int(start[1]) if start else None
        end = re.fullmatch(r'\[INFO DRT-0199\]\s+Number of violations = (\d+)\.', line)
        if end and iteration is not None:
            completed[iteration] = int(end[1])
            iteration = None
    for number, total in reversed(completed.items()):
        if saved_iterations is not None and number not in saved_iterations:
            continue
        if before_iteration is not None and number >= before_iteration:
            continue
        path = base.with_name(f'{base.name}-{number}.rpt')
        if not path.is_file():
            continue
        data = path.read_bytes()
        records = data.splitlines()
        listed, remainder = divmod(len(records),3)
        if remainder or listed>total or (listed!=total and (not allow_partial or not listed)) or (data and not data.endswith(b'\n')):
            continue
        counts = {}
        sources = Counter()
        for i in range(0,len(records),3):
            rule = re.fullmatch(rb'violation type: (.+)', records[i])
            layer = re.fullmatch(rb'\s*bbox = .+ on Layer (\S+)', records[i+2])
            if not rule or not layer or not records[i+1].lstrip().startswith(b'srcs:'):
                break
            sources.update(set(records[i+1].decode().split()[1:]))
            key = rule[1].decode()+' / '+layer[1].decode()
            counts[key] = counts.get(key,0)+1
        else:
            return dict(iteration=number, violations=total, listedMarkers=listed, complete=listed==total, rules=counts,
                        frequentSources=dict(sorted(sources.items(), key=lambda item: (-item[1],item[0]))[:10]),
                        report=dict(path=str(path),sha256=hashlib.sha256(data).hexdigest()))
    return None


def detail_layer_counts(lines, attempt, variant):
    """Read the last complete native violation table for the active detailed-route command."""
    base = attempt/'work/reports'/variant/'5_route_drc.rpt'
    calls = [i for i,line in enumerate(lines) if line.startswith('detailed_route ')]
    if not calls:
        return None
    command = shlex.split(lines[calls[-1]])
    if '-output_drc' not in command or command[command.index('-output_drc')+1:][:1] != [str(base)]:
        return None
    iteration = total = latest = None
    for i in range(calls[-1]+1,len(lines)):
        line = lines[i]
        if line == '[INFO DRT-0165] Start pin access.':
            iteration = total = latest = None
        elif line.startswith('[INFO DRT-0195]'):
            iteration = ROUTE_ITERATION.fullmatch(line)
            total = None
        elif line.startswith('[INFO DRT-0199]'):
            total = re.fullmatch(r'\[INFO DRT-0199\]\s+Number of violations = (\d+)\.',line)
        elif line.startswith('[INFO DRT-0267]') and iteration and total and int(total[1]) == 0:
            latest = dict(iteration=int(iteration[1]),violations=0,rules={})
        elif line.startswith('Viol/Layer') and iteration and total:
            layers = line.split()[1:]
            if not layers or len(set(layers)) != len(layers):
                continue
            rules = {}
            for j in range(i+1,len(lines)):
                row = lines[j].split()
                if lines[j].startswith('[INFO DRT-0267]'):
                    if rules and sum(sum(values.values()) for values in rules.values()) == int(total[1]):
                        latest = dict(iteration=int(iteration[1]),violations=int(total[1]),rules=rules)
                    break
                name = ' '.join(row[:-len(layers)])
                counts = row[-len(layers):]
                if not name or name in rules or not all(n.isdecimal() for n in counts):
                    break
                rules[name] = dict(zip(layers,map(int,counts)))
    return latest


def detail_iteration_elapsed(lines):
    """Sum per-iteration progress timers from one native detailed routing pass."""
    elapsed = {}
    iteration = None
    progress = False
    for line in lines:
        if line.startswith('[INFO DRT-0195]'):
            start = ROUTE_ITERATION.fullmatch(line)
            if not start or int(start[1]) != len(elapsed):
                return None
            iteration = int(start[1])
            elapsed[iteration] = 0
        if progress:
            match = re.fullmatch(r'    elapsed time = (\d+):([0-5]\d):([0-5]\d), memory = .+', line)
            if match:
                hours, minutes, seconds = map(int, match.groups())
                elapsed[iteration] = max(elapsed[iteration], hours*3600 + minutes*60 + seconds)
        progress = iteration is not None and re.fullmatch(r'    Completing \d+% with \d+ violations?\.',line) is not None
    if elapsed and sum(elapsed.values()):
        return dict(observedSeconds=sum(elapsed.values()),lastIteration=iteration,
                    lastIterationObservedSeconds=elapsed[iteration])


def detail_marker_progress(lines, attempt, variant):
    counts = detail_layer_counts(lines,attempt,variant)
    result = {'detailLayerCounts':counts} if counts is not None else {}
    latest = detail_marker_summary(lines,attempt,variant,allow_partial=True)
    if latest is None:
        return result
    if latest['complete']:
        result['detailMarkers'] = latest
        return result
    result['partialDetailMarkers'] = latest
    previous = detail_marker_summary(lines,attempt,variant)
    if previous is not None:
        result['detailMarkers'] = previous
    return result


def verify_detail_outputs(log, work, variant, config, seed):
    results = work/'results'/variant
    executable, = config['effective']['OPENROAD_EXE']
    native = detail_entry(verified_log_lines(log,routing_progress(log),config),results,seed,config.get('minAccessPoints'))
    db = results/'5_2_route.odb'
    metrics = work/'logs'/variant/'5_2_route.json'
    reports = work/'reports'/variant
    markers = reports/'5_route_drc.rpt'
    count = validate_route_drc(read(metrics))
    if markers.stat().st_size:
        raise ValueError('Detailed routing markers remain')
    connectivity = verify_routed_database(db,executable)
    antenna = verify_route_antennas(db,metrics,reports/'drt_antennas.log',executable)
    return dict(executed=native,database=ref(db),log=ref(log),metrics=ref(metrics),
                markerReport=ref(markers),drcCount=count,connectivity=connectivity,antennas=antenna)


def resume_native_verification(attempt):
    native = attempt/'native-success.json'
    if not native.is_file():
        return False
    outcome = attempt/'outcome.json'
    if not outcome.exists():
        return True
    return read(outcome).get('retryVerification') == ref(native)


def verification_retry(attempt, error):
    native = attempt/'native-success.json'
    if native.is_file() and isinstance(error, (OSError, subprocess.TimeoutExpired)):
        return dict(retryVerification=ref(native))
    return {}


def verify_first_pass_snapshot(source, candidate, executable):
    inspector = Path(__file__).with_name('m02_detail_snapshot_inventory.py')
    inventories = []
    for db in (source,candidate):
        binding = ref(db)
        process = subprocess.run([executable,'-no_init','-python','-exit',str(inspector)],
                                 env=dict(os.environ,M02_SNAPSHOT_DATABASE=str(db)),
                                 capture_output=True,text=True,check=True,timeout=120)
        line, = [line for line in process.stdout.splitlines() if line.startswith('M02_SNAPSHOT_INVENTORY ')]
        if ref(db)!=binding:
            raise ValueError('Database changed during snapshot inspection')
        inventories.append(dict(database=binding,inventory=json.loads(line.split(' ',1)[1])))
    original, routed = (row['inventory'] for row in inventories)
    if candidate.name == 'pin_access.odb':
        access = inspect_saved_detail_access(candidate, executable)
        if not access['reuseSavedAccess'] or routed['wiredSignalNets'] != original['wiredSignalNets']:
            raise ValueError('Incomplete pin access checkpoint or routed signal count changed')
        inventories[1]['savedPinAccess'] = access
    elif not routed['wiredSignalNets']:
        raise ValueError('Detailed-route snapshot lacks detailed wires')
    if any(original[k]!=routed[k] for k in ('top','instances','nets','placementSha256','connectivitySha256')):
        raise ValueError('Snapshot lacks detailed wires or differs from the source placement and netlist')
    return dict(source=inventories[0],snapshot=inventories[1],inspector=ref(inspector))


def inspect_snapshot_final_route(database, executable, directory, timeout):
    # A restarted router can report zero markers while the saved wires still violate spacing.
    binding = ref(database)
    checker = Path(__file__).with_name('m02_check_snapshot_final_route.tcl')
    markers = directory/'reopened-final.drc'
    log = directory/'reopened-final.log'
    if markers.exists():
        raise ValueError('Final route inspection requires a new marker report')
    with log.open('x') as stream:
        subprocess.run([executable,'-no_init','-threads','1','-exit',str(checker)],
                       env=dict(os.environ,M02_ROUTED_DATABASE=str(database),M02_ROUTE_MARKERS=str(markers)),
                       stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=timeout)
    lines = log.read_text().splitlines()
    observations = [line.split() for line in lines if line.startswith('M02_FINAL_CONNECTIVITY ')]
    if len(observations)!=1 or len(observations[0])!=3 or ref(database)!=binding:
        raise ValueError('Incomplete connectivity result or changed route database')
    _, routed, wires = observations[0]
    if routed not in ('0','1') or not wires.isdecimal():
        raise ValueError('Invalid final route connectivity observation')
    violations = 0
    has_markers = False
    with markers.open() as stream:
        for line in stream:
            has_markers |= bool(line.strip())
            violations += line.startswith('violation type:')
    if has_markers and not violations:
        raise ValueError('Unrecognized independent routing marker report')
    return dict(database=binding,checker=ref(checker),log=ref(log),markers=ref(markers),
                designIsRouted=routed=='1',wiredSignals=int(wires),routingViolations=violations,
                clean=routed=='1' and int(wires)>0 and not has_markers)


def latest_saved_interval(lines, attempt, variant, folder):
    iterations = set()
    for database in folder.glob('drt_iter*.odb'):
        match = re.fullmatch(r'drt_iter(0|[1-9][0-9]*)\.odb', database.name)
        if match and database.is_file():
            iterations.add(int(match[1]))
    if iterations:
        return detail_marker_summary(lines, attempt, variant, saved_iterations=iterations)
    return None


def inspect_interval_snapshot(summary, folder, executable, output, timeout):
    """Compare an interval report with DRC regenerated from its saved wires."""
    number = summary['iteration']
    database = folder/f'drt_iter{number}.odb'
    if not summary['complete'] or not database.is_file():
        return None
    report = checked(summary['report'])
    output.mkdir(parents=True, exist_ok=False)
    inspection = inspect_snapshot_final_route(database, executable, output, timeout)
    def identities(path):
        counts = Counter()
        with path.open() as stream:
            for marker in stream:
                objects = next(stream, None)
                location = next(stream, None)
                if objects is None or location is None:
                    raise ValueError('Incomplete route marker record')
                counts[(marker.strip(), tuple(sorted(objects.split()[1:])), location.strip())] += 1
        return counts
    native = identities(report)
    reopened = identities(checked(inspection['markers']))
    if sum(native.values()) != summary['violations']:
        raise ValueError('Native interval marker count changed')
    return dict(iteration=number,intervalReport=summary['report'],inspection=inspection,
                matchingMarkers=sum((native & reopened).values()),exactMatch=native==reopened)


def check_reopened_snapshot(capture_path, executable, timeout):
    capture = read(capture_path)
    inspection = capture['finalRouteInspection']
    if inspection['clean']:
        return
    if inspection['routingViolations']:
        script = Path(__file__).with_name('m02_receiver_clearance.py')
        output = capture_path.with_name('receiver-clearance.json')
        log = capture_path.with_name('receiver-clearance.log')
        env = dict(os.environ, M02_ROUTE_RECEIPT=str(capture_path.resolve()),
                   M02_CLEARANCE_OUTPUT=str(output.resolve()))
        env.pop('M02_INSTANCE', None)
        env.pop('M02_PIN', None)
        try:
            with log.open('w') as stream:
                subprocess.run([executable, '-no_init', '-threads', '1', '-python', '-exit', str(script)],
                               env=env, stdout=stream, stderr=subprocess.STDOUT, check=True,
                               timeout=min(timeout, 120))
            capture['receiverClearance'] = dict(report=ref(output), log=ref(log), inspector=ref(script))
        except (OSError, subprocess.SubprocessError) as error:
            capture['receiverClearance'] = dict(error=str(error), inspector=ref(script))
        save(capture_path, capture)
    raise ValueError('Reopened diagnostic route has unrouted signals or routing violations')


def latest_snapshot_receipt(branch, receiver=None):
    pattern = 'receiver-attempt-*/capture.json' if receiver else 'snapshot-attempt-*/capture.json'
    receipts = sorted(branch.glob(pattern),
                      key=lambda path: (path.stat().st_mtime_ns, str(path.parent)), reverse=True)
    for receipt in receipts:
        if read(receipt).get('verifiedFirstPassSnapshot') and (not receiver or read(receipt.parent/'inputs.json').get('receiverTrial') == ref(receiver)):
            return receipt
    raise ValueError('No verified first-pass snapshot is available for '+str(branch))


def archived_detail_snapshot(receipt, branch, route, config, variant, receiver=None, source=None):
    receipt = receipt.resolve(strict=True)
    attempt = receipt.parent
    if receipt.name != 'capture.json' or attempt.parent != branch or not attempt.name.startswith('receiver-attempt-' if receiver else 'snapshot-attempt-'):
        raise ValueError('Snapshot receipt belongs to another routing branch')
    capture = read(receipt)
    inputs = attempt/'inputs.json'
    if capture['inputs'] != ref(inputs) or capture['log'] != ref(attempt/'run.log'):
        raise ValueError('Snapshot inputs or routing log changed')
    settings = read(inputs)
    if settings['side'] != branch.name or settings['globalRoute'] != ref(branch/'global-route.json'):
        raise ValueError('Snapshot was captured from another global route')
    if settings.get('receiverTrial') != (ref(receiver) if receiver else None):
        raise ValueError('Snapshot belongs to another receiver trial')
    verified = capture.get('verifiedFirstPassSnapshot')
    if not verified or verified['source']['database'] != (ref(source) if receiver else route['database']):
        raise ValueError('Capture has no verified snapshot from this database')
    hook = attempt/'m02_detail_snapshots.tcl'
    work = attempt/'work'
    command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
    command = detail_checkpoint_command(command,['PRE_DETAIL_ROUTE_TCL='+str(hook)]) + ['do-5_2_route']
    if config.get('minAccessPoints'):
        plan_path = branch.parent/'prepared.json'
        plan = read(plan_path)
        if (not checkpoint_hook_supported(plan,config) or settings.get('plan') != ref(plan_path)
                or settings.get('accessPolicy') != plan['minAccessPointsHook']):
            raise ValueError('Snapshot access policy differs from the routing plan')
    if 'normalAccessCheckpoint' in settings or 'normalAccessDatabase' in settings:
        if receiver or settings.get('restartReceipt') or branch.name != 'research':
            raise ValueError('Normal pin access mixed with another snapshot source')
        normal = checked(settings['normalAccessCheckpoint'])
        bound = prior_access_database(normal,next_detail_attempt(branch),variant,
                                      dict(plan=ref(branch.parent/'prepared.json'),globalRoute=ref(branch/'global-route.json')),route)
        if settings['normalAccessDatabase'] != bound or ref(work/'results'/variant/'5_1_grt.odb')['sha256'] != bound['sha256']:
            raise ValueError('Captured routing inputs differ from normal pin access')
    if settings['snapshotHook'] != ref(hook) or settings['command'] != command:
        raise ValueError('Snapshot command differs from its routing plan')
    candidate = checked(verified['snapshot']['database']).resolve(strict=True)
    folder = work/'results'/variant/'snapshots/pass-1'
    if (candidate.parent != folder or not re.fullmatch(r'(?:drt_iter[0-9]+|pin_access)\.odb',candidate.name)
            or str(candidate.relative_to(attempt)) not in capture['snapshotFiles']):
        raise ValueError('Snapshot is outside the captured first routing pass')
    return candidate


def receiver_restart(branch, route, config, variant, receiver, source, record):
    binding = ref(receiver) if receiver else None
    executable = config['effective']['OPENROAD_EXE'][0]
    pattern = 'receiver-attempt-*/capture.json' if receiver else 'snapshot-attempt-*/capture.json'
    key = 'receiverRecovery' if receiver else 'snapshotRecovery'
    receipts = sorted(branch.glob(pattern),
                      key=lambda path: (path.stat().st_mtime_ns, str(path.parent)), reverse=True)
    history = []
    record[key] = dict(attempts=history, start='placement' if receiver else 'global-route')
    for receipt in receipts:
        try:
            inputs = receipt.parent/'inputs.json'
            if read(inputs).get('receiverTrial') != binding:
                continue
            capture = read(receipt)
            if capture['inputs'] != ref(inputs):
                raise ValueError('Capture inputs changed')
            if not capture.get('verifiedFirstPassSnapshot'):
                history.append(dict(receipt=ref(receipt), status=capture['status'], verifiedSnapshot=False))
                continue
            candidate = archived_detail_snapshot(receipt, branch, route, config, variant, receiver, source)
            verification = verify_first_pass_snapshot(source, candidate, executable)
        except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
            history.append(dict(path=str(receipt), rejected=str(error)))
            continue
        record.update(restartReceipt=ref(receipt), restartVerification=verification)
        record[key]['start'] = 'snapshot'
        return receipt, candidate
    return None, source


def inspect_saved_detail_access(database, executable):
    checker = Path(__file__).with_name('m02_inspect_saved_access.tcl')
    hook = checker.with_name('m02_detail_snapshots.tcl')
    binding = ref(database)
    process = subprocess.run([executable, '-no_init', '-threads', '1', '-exit', str(checker)],
                             env=dict(os.environ, M02_SNAPSHOT_DATABASE=str(database)),
                             capture_output=True, text=True, check=True, timeout=120)
    lines = process.stdout.splitlines()
    totals, = [line.split()[1:] for line in lines if line.startswith('M02_DETAIL_ACCESS ')]
    terms, pins, missing = map(int, totals)
    ports, = [int(line.split()[1]) for line in lines if line.startswith('M02_MISSING_PORTS ')]
    reuse, = [line.split()[1] for line in lines if line.startswith('M02_CAN_REUSE_ACCESS ')]
    classes = []
    examples = []
    for line in lines:
        if line.startswith('M02_MISSING_INSTANCE '):
            _, master, pin, instance, net, iterms, bterms = line.split()
            examples.append(dict(master=master, pin=pin, instance=instance, net=net,
                                 netInstanceTerminals=int(iterms), netPorts=int(bterms)))
        if line.startswith('M02_MISSING_PIN_CLASS '):
            _, master, pin, count = line.split()
            classes.append(dict(master=master, pin=pin, count=int(count)))
    if (ref(database) != binding or ports + sum(row['count'] for row in classes) != missing
            or reuse != str(int(terms > 0 and missing == 0))):
        raise ValueError('Inconsistent saved pin access inspection')
    return dict(database=binding, inspector=ref(checker), hook=ref(hook), instanceTerminals=terms,
                portPins=pins, missingPortAccess=ports, missingAccess=missing, reuseSavedAccess=reuse=='1',
                missingExamples=examples, missingByMasterPin=sorted(classes,key=lambda row: (-row['count'],row['master'],row['pin'])))


def verified_rail_route_input(receipt, plan_path, route_path):
    from m02_compare_ground_trial import compare
    trial = read(receipt)
    candidate = checked(trial['candidate'])
    if candidate != receipt.parent/'input.odb' or trial['candidate']['sha256'] == trial['inputDatabase']['sha256']:
        raise ValueError('Expected the separately exported supply-row candidate')
    proof = trial['localComparison']
    if proof != compare(checked(proof['trial'])) or not proof['localTargetFixVerified']:
        raise ValueError('Row trial lacks a reproducible local routing repair')
    extraction = read(checked(read(checked(proof['trial']))['extraction']))
    native = read(checked(extraction['source']))
    report = checked(proof['sourceReport'])
    pin_db = checked(trial['inputDatabase'])
    branch = route_path.parent
    config = read(plan_path)['branches']['research']
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    attempts = [path for path in pin_db.parents if path.parent == branch and re.fullmatch(r'detail-attempt-[0-9]+',path.name)]
    if len(attempts)!=1:
        raise ValueError('Row trial belongs to another routing branch')
    attempt, = attempts
    inputs = read(attempt/'access-inputs.json')
    if (pin_db != attempt/'work/results'/variant/'snapshots/pass-1/pin_access.odb'
            or report.parent != attempt/'work/reports'/variant
            or inputs['globalRoute'] != ref(route_path) or inputs['plan'] != ref(plan_path)
            or trial['inputDatabase'] != extraction['database'] or native['inspectedDatabase'] != extraction['database']
            or trial['targetMarkers'] != proof['targetMarkerNumbers'] or not trial['changedVddRows']
            or trial['insetDbu']!=20 or not trial['contacts']['passed']
            or not all(trial['grids'][net]['passed'] for net in ('VDD','VSS'))):
        raise ValueError('Row trial differs from its original marker, routing input or supply checks')
    return candidate


def capture_timeout_history(branch, request):
    pattern = 'receiver-attempt-*' if request.get('receiverTrial') else 'snapshot-attempt-*'
    timeouts = []
    for path in sorted(branch.glob(pattern+'/capture.json')):
        capture = read(path)
        if capture.get('status')!='timeout' or capture['snapshotFiles']:
            continue
        inputs = checked(capture['inputs'])
        if inputs!=path.parent/'inputs.json':
            raise ValueError('Capture timeout inputs belong to another attempt')
        prior = read(inputs)
        scope=('globalRoute','side','accessPolicy','receiverTrial','restartReceipt','normalAccessCheckpoint')
        if any(prior.get(key)!=request.get(key) for key in scope):
            continue
        if checked(capture['log'])!=path.parent/'run.log':
            raise ValueError('Capture timeout log belongs to another attempt')
        timeouts.append(dict(capture=ref(path),timeoutSeconds=prior['timeoutSeconds'],
                             sameHook=prior['snapshotHook']['sha256']==request.get('effectiveHookSha256', request['snapshotHook']['sha256'])))
    return timeouts


def capture_detail_snapshots(recovery, side, execute, timeout, restart=None, receiver=None):
    plan_path = recovery/'prepared.json'
    plan = read(plan_path)
    branch = recovery/side
    config = plan['branches'][side]
    source = branch/'global-route.json'
    route = read(source)
    origin = checked(route['log']).parent
    if origin.parent != branch or finished_route(plan_path,side,origin,route['command'],route['timeoutSeconds']) != route:
        raise ValueError('Snapshot source differs from the verified global route')
    hook = Path(__file__).with_name('m02_detail_snapshots.tcl').resolve(strict=True)
    if not checkpoint_hook_supported(plan,config):
        raise ValueError('Routing plan already supplies a detailed-route hook')
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    record = dict(globalRoute=ref(source),snapshotHook=ref(hook),side=side,timeoutSeconds=timeout)
    policy = None
    if config.get('minAccessPoints'):
        policy = checked(plan['minAccessPointsHook'])
        record.update(plan=ref(plan_path),accessPolicy=ref(policy))
    start_db = checked(route['database'])
    if receiver:
        receiver = receiver.resolve(strict=True)
        trial = read(receiver)
        if side != 'research':
            raise ValueError('Research routing trials require the research branch')
        if 'localComparison' in trial:
            start_db = verified_rail_route_input(receiver, plan_path, source)
        else:
            geometry = read(checked(trial['source']))
            if (side != 'research' or geometry['globalRoute'] != ref(source)
                    or geometry['database'] != route['database'] or not geometry['wholePlacementLegal']
                    or not geometry['moves'] or not trial['localRoutePassed'] or not trial['nativeMarkersMatch']
                    or not trial['inspection']['clean'] or trial['inspection']['wiredSignals'] != len(geometry['incidentNets'])
                    or trial.get('wholeGuideReadback') != route['guideReadback']):
                raise ValueError('Receiver trial does not match this verified research routing plan')
            start_db = checked(geometry['wholeCheckpoint'])
            if start_db == checked(route['database']):
                raise ValueError('Receiver trial requires a separate placement database')
        record.update(receiverTrial=ref(receiver), receiverPlacement=ref(start_db))
    placement_source = start_db
    if (receiver and restart is None) or restart == Path('latest'):
        required = restart == Path('latest')
        restart, start_db = receiver_restart(branch,route,config,variant,receiver,placement_source,record)
        if required and restart is None:
            history = record['receiverRecovery' if receiver else 'snapshotRecovery']['attempts']
            raise ValueError(f'No verified first-pass snapshot is available for {branch}: {history}')
    elif restart is not None:
        candidate = archived_detail_snapshot(restart,branch,route,config,variant,receiver,placement_source)
        record['restartReceipt'] = ref(restart.resolve())
        record['restartVerification'] = verify_first_pass_snapshot(start_db,candidate,config['effective']['OPENROAD_EXE'][0])
        start_db = candidate
    if side == 'research' and not receiver and restart is None:
        next_attempt = next_detail_attempt(branch)
        settings, checkpoint, database = select_access_checkpoint(next_attempt,variant,plan_path,source,route)
        if checkpoint:
            record.update(normalAccessCheckpoint=checkpoint, normalAccessDatabase=database)
            start_db = checked(database)
        if 'rejectedCheckpoints' in settings:
            record['rejectedAccessCheckpoints'] = settings['rejectedCheckpoints']
    force_access = policy is not None and restart is None and 'normalAccessCheckpoint' not in record
    hook_bytes = hook.read_bytes()
    if hashlib.sha256(hook_bytes).hexdigest() != record['snapshotHook']['sha256']:
        raise ValueError('Snapshot hook changed during preparation')
    if policy is not None:
        policy_bytes = policy.read_bytes()
        if hashlib.sha256(policy_bytes).hexdigest() != record['accessPolicy']['sha256']:
            raise ValueError('Access policy changed during snapshot preparation')
        hook_bytes = policy_bytes + f'\nset ::m02_force_snapshot_access {int(force_access)}\n'.encode() + hook_bytes
    record['effectiveHookSha256'] = hashlib.sha256(hook_bytes).hexdigest()
    if not execute:
        record['savedPinAccess'] = inspect_saved_detail_access(start_db, config['effective']['OPENROAD_EXE'][0])
        covered = record['savedPinAccess']['reuseSavedAccess']
        record['firstPassPinAccess'] = ('recompute-for-policy' if force_access else
                                        'reuse' if covered else 'recompute-missing-access')
        timeouts = capture_timeout_history(branch, record)
        if timeouts:
            record['previousTimeoutsWithoutSnapshot'] = timeouts
        prior = latest_recovery_attempt(branch, 'detailed-route', config)
        if record['firstPassPinAccess'] != 'reuse' and prior and 'receipt' in prior:
            log = checked(read(checked(prior['receipt']))['log'])
            elapsed = routing_progress(log, current_pass=True).get('nativePinAccessElapsedSeconds')
            if elapsed is not None:
                record['previousPinAccess'] = dict(attempt=prior['receipt'], elapsedSeconds=elapsed,
                                                   requestedTimeoutCoversPinAccess=timeout >= elapsed)
        return record
    from tempfile import mkdtemp
    attempt = Path(mkdtemp(prefix='receiver-attempt-' if receiver else 'snapshot-attempt-',dir=branch))
    # Keep the hook used by this attempt readable after later workflow updates.
    saved_hook = attempt/hook.name
    saved_hook.write_bytes(hook_bytes)
    record['snapshotHook'] = ref(saved_hook)
    work = attempt/'work'
    results = work/'results'/variant
    results.mkdir(parents=True)
    for key,name in [('database','5_1_grt.odb'),('constraints','5_1_grt.sdc'),('guide','route.guide')]:
        copy_checkpoint(start_db if key == 'database' else checked(route[key]),results/name)
    if 'normalAccessDatabase' in record and ref(results/'5_1_grt.odb')['sha256'] != record['normalAccessDatabase']['sha256']:
        raise ValueError('Normal pin access database changed during staging')
    if receiver and restart is None and ref(results/'5_1_grt.odb')['sha256'] != record['receiverPlacement']['sha256']:
        raise ValueError('Receiver placement changed during staging')
    if restart is not None and ref(results/'5_1_grt.odb')['sha256'] != record['restartVerification']['snapshot']['database']['sha256']:
        raise ValueError('Snapshot changed during staging')
    command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
    command = detail_checkpoint_command(command,['PRE_DETAIL_ROUTE_TCL='+str(saved_hook)]) + ['do-5_2_route']
    save(attempt/'inputs.json',dict(record,command=command))
    log = attempt/'run.log'
    status = 'interrupted'
    try:
        run_stage(command,runtime_environment(plan),log,timeout)
        status = 'native-complete'
    except subprocess.TimeoutExpired:
        status = 'timeout'
        raise
    except (subprocess.SubprocessError,OSError):
        status = 'failed'
        raise
    finally:
        if log.is_file():
            # A timeout can interrupt a write. These files require native readback before reuse.
            files = sorted((results/'snapshots').glob('pass-*/drt_iter*.odb'))
            access_checkpoint = results/'snapshots/pass-1/pin_access.odb'
            if access_checkpoint.is_file():
                files.append(access_checkpoint)
            capture = dict(inputs=ref(attempt/'inputs.json'),log=ref(log),status=status,
                           snapshotFiles=[str(p.relative_to(attempt)) for p in files])
            save(attempt/'capture.json',capture)
            first_pass = [p for p in files if p.parent.name=='pass-1' and re.fullmatch(r'drt_iter[0-9]+\.odb',p.name)]
            first_pass.sort(key=lambda p:int(p.stem[8:]),reverse=True)
            if access_checkpoint.is_file():
                first_pass.append(access_checkpoint)
            for candidate in first_pass:
                try:
                    capture['verifiedFirstPassSnapshot'] = verify_first_pass_snapshot(
                        placement_source,candidate,config['effective']['OPENROAD_EXE'][0])
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    capture.setdefault('rejectedSnapshots',{})[candidate.name] = str(error)
                else:
                    break
            try:
                lines = log.read_text(errors='replace').splitlines()
                # The wrapper logs the native arguments, including on runs with no outer command echo.
                if any(line.startswith('M02_SNAPSHOT_ROUTE_ARGS ') for line in lines):
                    lines = [line.replace('M02_SNAPSHOT_ROUTE_ARGS ', 'detailed_route ', 1)
                             if line.startswith('M02_SNAPSHOT_ROUTE_ARGS ') else line
                             for line in lines if not line.startswith('detailed_route ')]
                folder = results/'snapshots/pass-1'
                summary = latest_saved_interval(lines,attempt,variant,folder)
                if summary:
                    pair = inspect_interval_snapshot(summary,folder,
                        config['effective']['OPENROAD_EXE'][0],attempt/'interval-readback',120)
                    if pair:
                        capture['intervalSnapshotComparison'] = pair
            except (OSError,ValueError,subprocess.SubprocessError) as error:
                capture['intervalSnapshotInspectionError'] = str(error)
            save(attempt/'capture.json',capture)
    if status == 'native-complete':
        capture = read(attempt/'capture.json')
        capture['finalRouteInspection'] = inspect_snapshot_final_route(
            results/'5_2_route.odb',config['effective']['OPENROAD_EXE'][0],attempt,timeout)
        save(attempt/'capture.json',capture)
        check_reopened_snapshot(attempt/'capture.json', config['effective']['OPENROAD_EXE'][0], timeout)
    return read(attempt/'capture.json')


def receiver_finish_input(plan_path, receiver, capture_path):
    branch = plan_path.parent/'research'
    attempt = capture_path.parent
    if (capture_path.name != 'capture.json' or attempt.parent != branch
            or not attempt.name.startswith('receiver-attempt-')):
        raise ValueError('Receiver finish requires a whole-chip research routing capture')
    capture = read(capture_path)
    settings_path = checked(capture['inputs'])
    if settings_path != attempt/'inputs.json' or checked(capture['log']) != attempt/'run.log':
        raise ValueError('Receiver capture inputs or log belong to another attempt')
    settings = read(settings_path)
    trial = read(receiver)
    original_file = branch/'global-route.json'
    original = read(original_file)
    if 'localComparison' in trial:
        checkpoint = ref(verified_rail_route_input(receiver, plan_path, original_file))
    else:
        geometry = read(checked(trial['source']))
        if (geometry['globalRoute'] != ref(original_file) or geometry['database'] != original['database']
                or not trial['localRoutePassed'] or not trial['nativeMarkersMatch']
                or trial['wholeGuideReadback'] != original['guideReadback']):
            raise ValueError('Receiver finish differs from original plan, global route or placement trial')
        checkpoint = ref(checked(geometry['wholeCheckpoint']))
    if (settings['side'] != 'research' or settings['receiverTrial'] != ref(receiver)
            or settings['receiverPlacement'] != checkpoint or settings['globalRoute'] != ref(original_file)
            or original['plan'] != ref(plan_path)):
        raise ValueError('Receiver finish differs from original plan, global route or placement trial')
    return dict(receiverTrial=ref(receiver), receiverCapture=ref(capture_path), originalRoute=ref(original_file),
                database=checkpoint, constraints=original['constraints'], guide=original['guide'])


def finish_receiver_capture(plan_path, receiver, capture_path, execute, timeout):
    from m02_global_route_preview import export_preview
    from m02_regenerate_d_guides import finish_from_preview
    receiver = receiver.resolve(strict=True)
    capture_path = capture_path.resolve(strict=True)
    source = receiver_finish_input(plan_path, receiver, capture_path)
    capture = read(capture_path)
    inspection = capture.get('finalRouteInspection', {})
    if capture['status'] != 'native-complete' or not inspection.get('clean'):
        if execute:
            raise ValueError('Final GDS and PPA require a clean whole-chip detailed route: '+str(capture_path))
        return dict(status='awaiting clean whole-chip detailed route', capture=ref(capture_path),
                    routingStatus=capture['status'], snapshotFiles=len(capture['snapshotFiles']))
    attempt = capture_path.parent
    plan = read(plan_path)
    config = plan['branches']['research']
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(plan_path.parent/'research/work/results')
    inputs = read(checked(capture['inputs']))
    start = source['database']
    if 'restartReceipt' in inputs:
        original = read(checked(source['originalRoute']))
        archived = archived_detail_snapshot(checked(inputs['restartReceipt']),plan_path.parent/'research',
                    original,config,variant,receiver,checked(start))
        restart = inputs['restartVerification']
        if restart['source']['database'] != start or restart['snapshot']['database'] != ref(archived):
            raise ValueError('Receiver restart differs from the selected whole-chip placement')
        start = ref(archived)
    results = attempt/'work/results'/variant
    for name, binding in [('5_1_grt.odb',start),('5_1_grt.sdc',source['constraints']),('route.guide',source['guide'])]:
        checked_staged_input(results/name,binding,'Receiver routing input changed: '+name)
    saved_hook = checked(inputs['snapshotHook'])
    command = [f'WORK_HOME={attempt/"work"}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
    if (saved_hook != attempt/'m02_detail_snapshots.tcl' or
            inputs['command'] != detail_checkpoint_command(command,['PRE_DETAIL_ROUTE_TCL='+str(saved_hook)])+['do-5_2_route']):
        raise ValueError('Receiver detailed routing command differs from the selected plan')
    detail = verify_detail_outputs(checked(capture['log']),attempt/'work',variant,config,plan['seed'])
    if (inspection['database'] != detail['database'] or inspection['routingViolations'] != 0
            or not inspection['designIsRouted'] or checked(inspection['markers']).stat().st_size):
        raise ValueError('Independent whole-chip route inspection differs from native output')
    destination = attempt/'receiver-finish'
    if not execute and not destination.exists():
        return dict(status='ready for final GDS and PPA', database=detail['database'], capture=ref(capture_path))
    destination.mkdir(exist_ok=True)
    global_file = destination/'global-route.json'
    detail_file = destination/'detailed-route.json'
    with (destination/'handoff.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for path, value in ((global_file,source),(detail_file,detail)):
            if path == detail_file:
                detail['globalRoute'] = ref(global_file)
            if path.exists():
                if read(path) != value:
                    raise ValueError('Archived receiver handoff differs: '+path.name)
            elif execute:
                save(path,value)
            else:
                return dict(status='awaiting receiver handoff', missing=path.name)
    preview = export_preview(plan,'research',detail_file,detail,'detailed-route',execute)
    if 'layout' not in preview:
        return preview
    return finish_from_preview(plan_path,None,preview,detail,execute,timeout,receiver=source['receiverTrial'])


def checkpoint_hook_supported(plan, config):
    hooks = [arg for arg in config['command'] if arg.startswith('PRE_DETAIL_ROUTE_TCL=')]
    if not hooks:
        return not config.get('minAccessPoints')
    policy = Path(__file__).with_name('m02_min_access_points.tcl').resolve()
    return (config.get('minAccessPoints') == 2 and hooks == ['PRE_DETAIL_ROUTE_TCL='+str(policy)]
            and plan.get('minAccessPointsHook') == ref(policy))


def detail_checkpoint_command(command, access_args):
    if not access_args:
        return command
    return [arg for arg in command if not arg.startswith('PRE_DETAIL_ROUTE_TCL=')] + access_args


def prior_access_database(receipt, attempt, variant, settings, route):
    prior = receipt.parent
    if (prior.parent != attempt.parent or not re.fullmatch(r'detail-attempt-[0-9]+', prior.name)
            or int(prior.name.split('-')[-1]) >= int(attempt.name.split('-')[-1])
            or receipt.name != 'access-checkpoint.json'):
        raise ValueError('Pin access checkpoint belongs to another attempt')
    saved = read(receipt)
    database = prior/'work/results'/variant/'snapshots/pass-1/pin_access.odb'
    binding = saved['verification']['snapshot']['database']
    prior_inputs = read(prior/'access-inputs.json')
    if (binding != ref(database) or saved['globalRoute'] != settings['globalRoute']
            or saved['verification']['source']['database'] != route['database']
            or saved['inputs'] != ref(prior/'access-inputs.json')
            or prior_inputs['plan'] != settings['plan'] or prior_inputs['globalRoute'] != settings['globalRoute']
            or saved['log'] != ref(prior/'run.log')):
        raise ValueError('Pin access checkpoint provenance differs')
    return binding


def normal_access_inputs(attempt, route_path, variant, plan_path):
    manifest = attempt/'access-inputs.json'
    route = read(route_path)
    if not manifest.exists():
        return route['database'], []
    settings = read(manifest)
    if settings['globalRoute'] != ref(route_path) or settings['plan'] != ref(plan_path):
        raise ValueError('Pin access belongs to another global route')
    binding = route['database']
    mode = 'm02_capture_access.tcl'
    if settings.get('checkpoint'):
        receipt = checked(settings['checkpoint'])
        binding = prior_access_database(receipt,attempt,variant,settings,route)
        mode = 'm02_resume_access.tcl'
    hook = checked(settings['hook'])
    if hook != attempt/mode:
        raise ValueError('Pin access hook belongs to another attempt')
    return binding, ['PRE_DETAIL_ROUTE_TCL='+str(hook)]


def next_detail_attempt(branch):
    number = next(n for n in range(1,100000) if not (branch/f'detail-attempt-{n}').exists())
    return branch/f'detail-attempt-{number}'


def select_access_checkpoint(attempt, variant, plan_path, source, global_result):
    number = int(attempt.name.split('-')[-1])
    checkpoint = None
    settings = dict(plan=ref(plan_path),globalRoute=ref(source))
    rejected = {}
    database = global_result['database']
    for n in range(number-1, 0, -1):
        path = attempt.parent/f'detail-attempt-{n}'/'access-checkpoint.json'
        if not path.is_file():
            continue
        try:
            candidate = ref(path)
            database = prior_access_database(checked(candidate),attempt,variant,settings,global_result)
        except (OSError, ValueError, KeyError, TypeError) as error:
            rejected[path.parent.name] = str(error)
            continue
        checkpoint = candidate
        break
    if rejected:
        settings['rejectedCheckpoints'] = rejected
    return settings, checkpoint, database


def snapshot_detail_record(recovery, side, route, capture_path):
    branch = recovery/side
    source = branch/'global-route.json'
    plan_path = recovery/'prepared.json'
    attempt = capture_path.parent
    if (attempt.parent != branch or not attempt.name.startswith('snapshot-attempt-')
            or capture_path.name != 'capture.json' or route['plan'] != ref(plan_path)):
        raise ValueError('Final snapshot belongs to another routing plan')
    capture = read(capture_path)
    inspection = capture.get('finalRouteInspection', {})
    if capture['status'] != 'native-complete' or not inspection.get('clean'):
        raise ValueError('Final snapshot requires completed clean routing')
    log = attempt/'run.log'
    inputs = attempt/'inputs.json'
    if capture['inputs'] != ref(inputs) or capture['log'] != ref(log):
        raise ValueError('Snapshot inputs or log changed')
    settings = read(inputs)
    if settings['side'] != side or settings['globalRoute'] != ref(source) or 'receiverTrial' in settings:
        raise ValueError('Snapshot differs from the original routing branch')
    plan = read(plan_path)
    config = plan['branches'][side]
    work = attempt/'work'
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    results = work/'results'/variant
    start = route['database']
    if 'restartReceipt' in settings:
        archived = archived_detail_snapshot(checked(settings['restartReceipt']),branch,route,config,variant)
        start = ref(archived)
        if start != settings['restartVerification']['snapshot']['database']:
            raise ValueError('Snapshot restart database changed')
    elif 'normalAccessCheckpoint' in settings:
        start = prior_access_database(checked(settings['normalAccessCheckpoint']),next_detail_attempt(branch),
                                      variant,dict(plan=ref(plan_path),globalRoute=ref(source)),route)
        if start != settings['normalAccessDatabase']:
            raise ValueError('Snapshot pin access database changed')
    for name, binding in [('5_1_grt.odb',start),('5_1_grt.sdc',route['constraints']),('route.guide',route['guide'])]:
        checked_staged_input(results/name,binding,'Snapshot staged input differs: '+name)
    hook = attempt/'m02_detail_snapshots.tcl'
    base = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
    command = detail_checkpoint_command(base,['PRE_DETAIL_ROUTE_TCL='+str(hook)])+['do-5_2_route']
    if (settings['snapshotHook'] != ref(hook) or settings['effectiveHookSha256'] != ref(hook)['sha256']
            or settings['command'] != command or settings.get('accessPolicy') !=
            (plan['minAccessPointsHook'] if config.get('minAccessPoints') else None)):
        raise ValueError('Snapshot hook, access policy or command changed')
    detail = verify_detail_outputs(log,work,variant,config,plan['seed'])
    if (inspection['database'] != detail['database'] or not inspection['designIsRouted']
            or inspection['wiredSignals'] <= 0 or inspection['routingViolations'] != 0
            or checked(inspection['markers']).stat().st_size):
        raise ValueError('Independent route inspection differs from native output')
    return dict(globalRoute=ref(source),command=command,snapshotCapture=ref(capture_path),**detail)


def completed_snapshot(branch):
    receipts = sorted(branch.glob('snapshot-attempt-*/capture.json'),
                      key=lambda p: (p.stat().st_mtime_ns, str(p)), reverse=True)
    for path in receipts:
        capture = read(path)
        if capture.get('status') == 'native-complete' and capture.get('finalRouteInspection', {}).get('clean'):
            return path
    return None


def detailed_route(recovery, side, timeout, global_result, *, verify_only=False, guide_source=None, snapshot=None):
    directory = guide_source.parent if guide_source is not None else recovery/side
    plan = read(recovery/'prepared.json')
    with (nullcontext() if verify_only else branch_lock(directory.parent,directory.name)) as locks:
        source = guide_source if guide_source is not None else directory/'global-route.json'
        if read(source)!=global_result:
            raise ValueError('Verified global route changed before detailed routing')
        receipt = directory/'detailed-route.json'
        previous = read(receipt) if verify_only or receipt.is_file() else None
        if previous and previous.get('snapshotCapture'):
            archived = checked(previous['snapshotCapture'])
            if snapshot and snapshot != archived:
                raise ValueError('Another snapshot already supplied the detailed route')
            snapshot = archived
        if not previous and snapshot is None and guide_source is None:
            snapshot = completed_snapshot(directory)
        if snapshot:
            if guide_source is not None:
                raise ValueError('Snapshot handoff requires the original routing branch')
            record = snapshot_detail_record(recovery,side,global_result,snapshot)
            if previous and previous != record:
                raise ValueError('Existing detailed route differs from snapshot')
            if not previous:
                save(receipt,record)
            return record
        resume_native = False
        if previous:
            if previous['globalRoute'] != ref(source):
                raise ValueError('Saved detail route belongs to another global route')
            log = checked(previous['log'])
            attempt = log.parent
            if attempt.parent!=directory or not attempt.name.startswith('detail-attempt-'):
                raise ValueError('Saved detailed routing belongs to another branch')
        else:
            attempt = next_detail_attempt(directory)
            number = int(attempt.name.split('-')[-1])
            last = directory/f'detail-attempt-{number-1}'
            if resume_native_verification(last):
                attempt = last
                resume_native = True
            log = attempt/'run.log'
        config = plan['branches'][side]
        variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(recovery/side/'work/results')
        work = attempt/'work'
        results = work/'results'/variant
        results.mkdir(parents=True,exist_ok=True)
        access_manifest = attempt/'access-inputs.json'
        if (not previous and not resume_native and side == 'research'
                and checkpoint_hook_supported(plan,config)):
            settings, checkpoint, database = select_access_checkpoint(
                attempt,variant,recovery/'prepared.json',source,global_result)
            hook = attempt/('m02_resume_access.tcl' if checkpoint else 'm02_capture_access.tcl')
            snapshot_hook = Path(__file__).with_name('m02_detail_snapshots.tcl')
            if config.get('minAccessPoints'):
                policy = checked(plan['minAccessPointsHook'])
                hook.write_bytes(policy.read_bytes()+b'\n'+snapshot_hook.read_bytes())
            else:
                copy_checkpoint(snapshot_hook,hook)
            save(access_manifest,dict(settings,hook=ref(hook),checkpoint=checkpoint))
            access_args = ['PRE_DETAIL_ROUTE_TCL='+str(hook)]
        else:
            database, access_args = normal_access_inputs(attempt,source,variant,recovery/'prepared.json')
        for key,name in [('database','5_1_grt.odb'),('constraints','5_1_grt.sdc'),('guide','route.guide')]:
            src = checked(database if key == 'database' else global_result[key])
            if (previous or resume_native) and not (results/name).is_file():
                raise ValueError('Missing archived detailed-route input')
            copy_checkpoint(src,results/name)
        cmd = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
        cmd = detail_checkpoint_command(cmd,access_args) + ['do-5_2_route']
        try:
            if not previous:
                native_receipt = attempt/'native-success.json'
                if not resume_native:
                    run_stage(cmd,runtime_environment(plan),log,timeout,pass_fds=locks)
                binding = dict(plan=ref(recovery/'prepared.json'),globalRoute=ref(source),
                               command=cmd,log=ref(log),exitCode=0)
                if access_manifest.is_file():
                    binding['accessInputs'] = ref(access_manifest)
                saved = read(native_receipt) if resume_native else None
                # Older receipts predate output hashes. They still undergo full native verification below.
                if saved is None or 'outputs' in saved:
                    binding['outputs'] = dict(database=ref(results/'5_2_route.odb'),
                                              metrics=ref(work/'logs'/variant/'5_2_route.json'),
                                              markers=ref(work/'reports'/variant/'5_route_drc.rpt'),
                                              antennas=ref(work/'reports'/variant/'drt_antennas.log'))
                if resume_native:
                    if saved != binding:
                        raise ValueError('Native detailed route differs from the completed command or its outputs')
                else:
                    save(native_receipt,binding)
            record = dict(globalRoute=ref(source),command=cmd,
                          **verify_detail_outputs(log,work,variant,config,plan['seed']))
            if access_manifest.is_file():
                record['accessInputs'] = ref(access_manifest)
            if previous and previous != record:
                raise ValueError('Detailed-route receipt differs from current native evidence')
        except (OSError, subprocess.SubprocessError, ValueError, KeyboardInterrupt) as exc:
            # A completed router can resume output verification directly. Preserve that receipt.
            if isinstance(exc, KeyboardInterrupt) and (attempt/'native-success.json').is_file():
                raise
            if not previous and log.exists():
                status = dict(status='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'failed',
                              command=cmd,globalRoute=ref(source),log=ref(log),error=type(exc).__name__,
                              progress=routing_progress(log),reason=str(exc),**verification_retry(attempt,exc))
                try:
                    status['executed'] = detail_entry(verified_log_lines(log,status['progress'],config),results,plan['seed'],config.get('minAccessPoints'))
                except ValueError as missing:
                    status['entryError'] = str(missing)
                save(attempt/'outcome.json',status)
                candidate = results/'snapshots/pass-1/pin_access.odb'
                if access_manifest.is_file() and candidate.is_file():
                    try:
                        verification = verify_first_pass_snapshot(checked(global_result['database']),candidate,
                                                                  config['effective']['OPENROAD_EXE'][0])
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        status['rejectedAccessCheckpoint'] = str(error)
                        save(attempt/'outcome.json',status)
                    else:
                        save(attempt/'access-checkpoint.json',dict(globalRoute=ref(source),
                             inputs=ref(access_manifest),log=ref(log),verification=verification))
            raise
        if not previous:
            save(receipt,record)
        return record


def finish_outputs(work, variant, openroad, klayout):
    native = inspect(work,variant)
    results = work/'results'/variant
    layout = verify_final_gds(results/'6_final.odb',results/'6_final.gds',openroad,klayout)
    return dict(native=native,metrics=native_metrics(native),layout=layout,gds=ref(results/'6_final.gds'))


def finish_recovery(recovery, side, timeout, global_result, detail, *, verify_only=False, guide_source=None):
    branch = recovery/side
    directory = guide_source.parent if guide_source is not None else branch
    plan = read(recovery/'prepared.json')
    config = plan['branches'][side]
    with (nullcontext() if verify_only else branch_lock(directory.parent,directory.name)) as locks:
        source = directory/'detailed-route.json'
        if read(source)!=detail or checked(detail['globalRoute'])!=directory/'global-route.json':
            raise ValueError('Detailed route and global checkpoint differ before finish')
        if read(directory/'global-route.json')!=global_result:
            raise ValueError('Global route changed before finish')
        if guide_source is not None:
            if side != 'research' or guide_source != directory/'global-route.json':
                raise ValueError('Expected regenerated research guides')
            receiver = global_result.get('receiverTrial')
            if receiver:
                origin_file = checked(global_result['originalRoute'])
                capture_file = checked(global_result['receiverCapture'])
                if (directory != capture_file.parent/'receiver-finish' or
                        global_result != receiver_finish_input(recovery/'prepared.json',checked(receiver),capture_file)):
                    raise ValueError('Receiver finish uses a different whole-chip routing attempt')
            else:
                guide = read(checked(global_result['guideReceipt']))
                inputs = read(checked(guide['inputs']))
                if (checked(inputs['plan']) != recovery/'prepared.json' or inputs['seed'] != plan['seed']
                        or guide['outputs']['database'] != global_result['database']
                        or guide['outputs']['guide'] != global_result['guide']):
                    raise ValueError('Guide regeneration differs from the selected experiment')
            preview = read(directory/'detailed-route-preview/preview.json')
            if (preview['route'] != ref(source) or preview['database'] != detail['database']
                    or preview['layout']['top'] != 'ibex_top'):
                raise ValueError('Whole-chip Ibex detailed-route preview required before finish')
        receipt = directory/'finish.json'
        previous = read(receipt) if verify_only or receipt.exists() else None
        completed = None
        if previous:
            attempt = checked(previous['log']).parent
            if attempt.parent!=directory or not attempt.name.startswith('finish-attempt-'):
                raise ValueError('Finish receipt belongs to another branch')
        else:
            number = next(n for n in range(1,100000) if not (directory/f'finish-attempt-{n}').exists())
            attempt = directory/f'finish-attempt-{number}'
            last = directory/f'finish-attempt-{number-1}'
            if resume_native_verification(last):
                attempt = last
                completed = read(last/'native-success.json')
        work = attempt/'work'
        var = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
        for binding,category,name in [(detail['database'],'results','5_2_route.odb'),
                (global_result['constraints'],'results','5_1_grt.sdc'),(detail['metrics'],'logs','5_2_route.json'),
                (detail['markerReport'],'reports','5_route_drc.rpt')]:
            destination = work/category/var/name
            if (previous or completed is not None) and not destination.is_file():
                raise ValueError('Missing archived finish input')
            destination.parent.mkdir(parents=True,exist_ok=True)
            copy_checkpoint(checked(binding),destination)
        base = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
        recorded = previous if previous else completed
        options = research_stream_options(base,attempt,recorded['command'] if recorded is not None else None) if side=='research' else []
        cmd = [*base,*options,*STAGES[-1][1]]
        variables = dict(arg.split('=',1) for arg in base if '=' in arg)
        log = attempt/'run.log'
        try:
            if not previous:
                if completed is None:
                    run_stage(cmd,runtime_environment(plan),log,timeout,pass_fds=locks)
                results = work/'results'/var
                native = dict(plan=ref(recovery/'prepared.json'),detailRoute=ref(source),
                              command=cmd,log=ref(log),exitCode=0,
                              database=ref(results/'6_final.odb'),gds=ref(results/'6_final.gds'))
                if completed is None:
                    save(attempt/'native-success.json',native)
                elif completed != native:
                    raise ValueError('Native finish differs from the completed command or final layout')
            record = dict(detailRoute=ref(source),command=cmd,log=ref(log),
                          **finish_outputs(work,var,variables['OPENROAD_EXE'],variables['KLAYOUT_EXE']))
            placement_logs = checked(config['originalLog']).parent
            origin = global_result
            if guide_source is not None and receiver:
                origin = read(origin_file)
                record.update(receiverTrial=receiver, receiverCapture=global_result['receiverCapture'])
            elif guide_source is not None:
                origin = read(checked(read(checked(inputs['checkpoint']))['source']))
                record['guideRegeneration'] = dict(receipt=global_result['guideReceipt'], inputs=guide['inputs'],
                    log=ref(checked(guide['log'])), script=ref(checked(inputs['script'])), seed=inputs['seed'])
            global_logs = checked(origin['log']).parent/'work/logs'/var
            detail_logs = checked(detail['metrics']).parent
            record['seeds'] = verify_native_seeds(placement_logs,global_logs,plan['seed'],detail_logs=detail_logs)
            record['supplies'] = verify_final_supplies(work/'results'/var/'6_final.odb',variables['OPENROAD_EXE'])
            if previous and previous!=record:
                raise ValueError('Archived finish differs from native output')
        except (OSError,subprocess.SubprocessError,ValueError) as exc:
            if not previous and log.exists():
                save(attempt/'outcome.json',dict(status='timeout' if isinstance(exc,subprocess.TimeoutExpired) else 'failed',
                     detailRoute=ref(source),command=cmd,log=ref(log),error=str(exc),**verification_retry(attempt,exc)))
            raise
        if not previous:
            save(receipt,record)
        return record


def official_config_at(config, source, destination):
    """Translate only the official branch's workspace, retaining every physical input."""
    origin = source/'official/work'
    work = destination/'official/work'
    previous = 'WORK_HOME='+str(origin)
    if config['command'].count(previous)!=1:
        raise ValueError('Official command uses an unexpected workspace')
    results, = config['effective']['RESULTS_DIR']
    suffix = Path(results).relative_to(origin/'results')
    command = ['WORK_HOME='+str(work) if arg==previous else arg for arg in config['command']]
    effective = dict(config['effective'],RESULTS_DIR=[str(work/'results'/suffix)])
    hook_name = 'access-route-hooks.tcl' if config.get('minAccessPoints') else 'route-hooks.tcl'
    source_hook = source/hook_name
    destination_hook = destination/hook_name
    hook_arg = 'PRE_GLOBAL_ROUTE_TCL='+str(source_hook)
    if (effective.get('PRE_GLOBAL_ROUTE_TCL')==[str(source_hook)] and command.count(hook_arg)==1
            and source_hook.read_bytes()==destination_hook.read_bytes()):
        command[command.index(hook_arg)] = 'PRE_GLOBAL_ROUTE_TCL='+str(destination_hook)
        effective['PRE_GLOBAL_ROUTE_TCL'] = [str(destination_hook)]
    return dict(config,command=command,effective=effective)


def shared_official_finish(recovery, plan, *, bind=False, assignment_reader=None):
    """Revalidate the assigned official control under this exact recovery configuration."""
    branch = recovery/'official'
    marker = branch/'shared-finish.json'
    if 'sharedOfficialReadback' not in plan:
        if marker.exists():
            raise ValueError('Bound official finish lacks a shared reference in the recovery plan')
        return None
    def has_local_route():
        return not marker.exists() and (any(branch.glob('attempt-*')) or (branch/'global-route.json').exists())

    if has_local_route():
        return None
    lock = branch_lock(recovery,'official') if bind else nullcontext()
    with lock:
        if has_local_route():
            return None
        shared = read(checked(plan['sharedOfficialReadback']))
        origin = checked(shared['sourceReadback']).parent.parent/recovery.name
        file = origin/'official/finish.json'
        if file.is_file():
            source = read(origin/'prepared.json')
            matched = (source['seed']==plan['seed'] and source['point']==shared['sourcePoint']
                       and shared['targetPoint']==plan['point'] and source['officialResult']==plan['officialResult']==shared['result']
                       and checked(source['reference']).read_bytes()==checked(plan['reference']).read_bytes()
                       and official_config_at(source['branches']['official'],origin,recovery)==plan['branches']['official'])
            if matched:
                reader = assigned_pairs if assignment_reader is None else assignment_reader
                handoff,layout,pairs = reader(origin.parent.parent.parent)
                pair, = [settings for row,settings in pairs if row['seed']==plan['seed']]
                prepare_locked(handoff,layout,pair,origin.parent,origin,verify_only=True,assignment_reader=reader,**recovery_settings(plan))
                route = read(origin/'official/global-route.json')
                attempt = checked(route['log']).parent
                if (attempt.parent!=file.parent or
                    finished_route(origin/'prepared.json','official',attempt,route['command'],route['timeoutSeconds'])!=route):
                    raise ValueError('Shared official global route differs from native output')
                detail = detailed_route(origin,'official',None,route,verify_only=True)
                finish = finish_recovery(origin,'official',None,route,detail,verify_only=True)
                binding = dict(plan=ref(recovery/'prepared.json'),sourcePlan=ref(origin/'prepared.json'),
                               reference=plan['sharedOfficialReadback'],finish=ref(file))
                if marker.is_file() and read(marker)!=binding:
                    raise ValueError('Shared official finish differs from recorded binding')
                if bind and not marker.exists():
                    save(marker,binding)
                return binding,finish
        if marker.exists():
            raise ValueError('Bound official recovery no longer matches its native source')
        return None


def comparison_record(recovery, report, finished):
    official,research = (finished[side]['metrics'] for side in ('official','research'))
    finishes = {}
    for side,record in finished.items():
        marker = recovery/side/'shared-finish.json'
        if side=='official' and marker.is_file():
            source = checked(read(marker)['finish'])
            if read(source)!=record:
                raise ValueError('Comparison uses another shared official finish')
        else:
            source = recovery/side/'finish.json'
        finishes[side] = ref(source)
    return dict(plan=ref(recovery/'prepared.json'),point=report['point'],seed=report['seed'],finishes=finishes,
                official=official,research=research,researchMinusOfficial={k:research[k]-v for k,v in official.items()})


def publish_comparison(recovery, expected):
    result = recovery/'paired-comparison.json'
    with (recovery/'comparison.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if result.exists():
            if read(result)!=expected:
                raise ValueError('Published recovery comparison differs from final reports')
        else:
            save(result,expected)


def live_route_worker(branch, attempt, stage, config, proc=Path('/proc')):
    """Identify a live router by executable, thread setting and this attempt's exact metrics target."""
    if stage not in ('global-route','detailed-route'):
        return None
    script, metrics = (('global_route.tcl','5_1_grt.json') if stage == 'global-route'
                       else ('detail_route.tcl','5_2_route.json'))
    effective = config['effective']
    variant = Path(effective['RESULTS_DIR'][0]).relative_to(branch/'work/results')
    target = attempt/'work/logs'/variant/metrics
    return find_router(Path(effective['OPENROAD_EXE'][0]), effective['NUM_CORES'][0], script, target, proc)


def find_router(executable, threads, script, target, proc=Path('/proc'), attempt_log=None):
    executable = executable.resolve()
    for directory in proc.glob('[0-9]*'):
        try:
            if (directory/'exe').readlink() != executable:
                continue
            argv = os.fsdecode((directory/'cmdline').read_bytes()).rstrip(chr(0)).split(chr(0))
            options = set(zip(argv,argv[1:]))
            if (('-metrics',str(target)) in options and ('-threads',threads) in options
                    and any(Path(arg).name == script for arg in argv)):
                if attempt_log is not None:
                    # The baseline reuses its metrics target across retries. Its wrapper
                    # writes stdout to the numbered log specific to this attempt.
                    status = (directory/'status').read_text()
                    parent = re.search(r'^PPid:\s*(\d+)$', status, re.MULTILINE)
                    if not parent or not (proc/parent[1]/'fd/1').samefile(attempt_log):
                        continue
                # Linux fields 14, 15 and 22 are process CPU and start time.
                # The parenthesized command name may itself contain spaces or ')'.
                fields = (directory/'stat').read_text().rsplit(')',1)[1].split()
                if fields[0] in ('Z','X','x'):
                    continue
                return dict(pid=int(directory.name),metricsTarget=str(target),processState=fields[0],
                            startTicks=int(fields[19]),cpuTicks=int(fields[11])+int(fields[12]),
                            ticksPerSecond=os.sysconf('SC_CLK_TCK'))
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return None


def live_finish_worker(branch, attempt, config, proc=Path('/proc')):
    """Track the make process that owns this finish log through GDS stream-out."""
    command = [f'WORK_HOME={attempt}/work' if arg.startswith('WORK_HOME=') else arg
               for arg in config['command'][:-1]]
    targets = STAGES[-1][1]
    expected = [command + list(targets)]
    stream = attempt/'research-stream-grid.lyt'
    if branch.name == 'research' and stream.is_file():
        expected.append(command + ['KLAYOUT_TECH_FILE='+str(stream.resolve())] + list(targets))
    executable = Path(command[0]).resolve()
    for directory in proc.glob('[0-9]*'):
        try:
            if (directory/'exe').readlink() != executable:
                continue
            argv = os.fsdecode((directory/'cmdline').read_bytes()).rstrip(chr(0)).split(chr(0))
            if argv not in expected or not (directory/'fd/1').samefile(attempt/'run.log'):
                continue
            fields = (directory/'stat').read_text().rsplit(')',1)[1].split()
            if fields[0] not in ('Z', 'X', 'x'):
                return dict(pid=int(directory.name), startTicks=int(fields[19]), processState=fields[0])
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return None


def latest_recovery_attempt(branch, stage, config, *, config_branch=None):
    config_branch = branch if config_branch is None else config_branch
    prefix, targets, parent_key, parent_file = {
        'global-route':('attempt-',['do-5_1_grt'],'plan',branch.parent/'prepared.json'),
        'detailed-route':('detail-attempt-',['do-5_2_route'],'globalRoute',branch/'global-route.json'),
        'finish':('finish-attempt-',STAGES[-1][1],'detailRoute',branch/'detailed-route.json')
    }[stage]
    attempts = [p for p in branch.glob(prefix+'*') if p.is_dir() and p.name[len(prefix):].isdecimal()]
    if not attempts:
        return None
    attempt = max(attempts,key=lambda p:int(p.name[len(prefix):]))
    state = dict(stage=stage,attempt=attempt.name,status='attempt-recorded')
    outcome = attempt/'outcome.json'
    if not outcome.is_file():
        log = attempt/'run.log'
        if stage=='finish' and log.is_file():
            worker = live_finish_worker(branch,attempt,config)
            if worker:
                state.update(status='running',worker=worker)
        elif log.is_file():
            progress = routing_progress(log,current_pass=(stage=='detailed-route'))
            if progress.get('pinAccessStarted'):
                if stage=='global-route':
                    routing_entry(branch,attempt,config,progress)
                    lines = verified_log_lines(log,progress,config)
                    if config.get('incrementalPlacement'):
                        state['placementChecks'] = placement_checkpoints(lines,config.get('freeSites',False))
                    repair=design_repair_progress(lines)
                    if repair:
                        state['designRepair']=repair
                    congestion=congestion_progress(branch,attempt,config,progress)
                    if congestion:
                        state['congestion']=congestion
                else:
                    seed, = config['effective']['GRT_SEED']
                    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(config_branch/'work/results')
                    results = attempt/'work/results'/variant
                    lines = verified_log_lines(log,progress,config)
                    detail_entry(lines,results,int(seed),config.get('minAccessPoints'))
                    state.update(detail_marker_progress(lines,attempt,variant))
                    parent = read(parent_file)
                    parent['database'], _ = normal_access_inputs(attempt,parent_file,variant,config_branch.parent/'prepared.json')
                    for key,name in [('database','5_1_grt.odb'),('constraints','5_1_grt.sdc'),('guide','route.guide')]:
                        checked_staged_input(results/name, parent[key], 'Staged detailed-route checkpoint differs: '+key)
                state['routingProgress'] = progress
            worker = live_route_worker(config_branch,attempt,stage,config)
            if worker:
                state.update(status='running',worker=worker,routingProgress=progress)
        return state
    record = read(outcome)
    work = attempt/'work'
    command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in config['command'][:-1]]
    if stage == 'finish' and branch.name == 'research':
        command += research_stream_options(command,attempt,record['command'])
    if stage == 'detailed-route':
        variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(config_branch/'work/results')
        _, access_args = normal_access_inputs(attempt,parent_file,variant,config_branch.parent/'prepared.json')
        command = detail_checkpoint_command(command,access_args)
    log = checked(record['log'])
    if (log!=attempt/'run.log' or record[parent_key]!=ref(parent_file) or record['command']!=command+targets
            or record['status'] not in ('failed','timeout')
            or (stage!='finish' and (record['error']=='TimeoutExpired')!=(record['status']=='timeout'))):
        raise ValueError('Recovery outcome differs from assigned branch or command')
    state.update(status=record['status'],receipt=ref(outcome))
    if 'retryVerification' in record:
        if stage not in ('detailed-route','finish') or checked(record['retryVerification']) != attempt/'native-success.json':
            raise ValueError('Verification retry belongs to another native attempt')
        state['retryVerification'] = record['retryVerification']
    if stage!='finish':
        progress = routing_progress(log)
        if record['progress']!=progress:
            raise ValueError('Recovery progress differs from saved native log')
        state['routingProgress'] = progress
        if stage=='detailed-route' and progress.get('pinAccessStarted'):
            variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(config_branch/'work/results')
            lines = verified_log_lines(log,progress,config)
            results = attempt/'work/results'/variant
            parent = read(parent_file)
            parent['database'], _ = normal_access_inputs(attempt,parent_file,variant,config_branch.parent/'prepared.json')
            for key,name in [('database','5_1_grt.odb'),('constraints','5_1_grt.sdc'),('guide','route.guide')]:
                checked_staged_input(results/name, parent[key], 'Archived detailed-route input differs: '+key)
            if 'executed' in record:
                seed, = config['effective']['GRT_SEED']
                if detail_entry(lines,results,int(seed),config.get('minAccessPoints'))!=record['executed']:
                    raise ValueError('Detailed-route seed or executed command differs')
            state.update(detail_marker_progress(lines,attempt,variant))
            elapsed = detail_iteration_elapsed(lines)
            if elapsed:
                state['detailIterationTiming'] = elapsed
        if stage=='global-route':
            lines = verified_log_lines(log,progress,config)
            if config.get('incrementalPlacement'):
                state['placementChecks'] = placement_checkpoints(lines,config.get('freeSites',False))
            repair=design_repair_progress(lines)
            if repair:
                state['designRepair']=repair
            congestion=congestion_progress(branch,attempt,config,progress)
            if congestion:
                state['congestion']=congestion
    return state


def recovery_readback(root, design, point, seed, library, *, publish=False, threads=1, full_capacity=False, incremental_placement=False, free_sites=False, min_access_points=None, assignment_reader=None):
    reader = assigned_pairs if assignment_reader is None else assignment_reader
    handoff,layout,pairs = reader(root)
    sample,pair = next((row,p) for row,p in pairs if row['seed']==seed)
    if handoff['library']!=library or sample['point']!=point or read(checked(sample['design']))!=design:
        raise ValueError('Routing recovery belongs to another DOE assignment')
    directory = pair_directory(root)/f'seed-{seed}'
    recovery = recovery_path(directory,threads,full_capacity,incremental_placement,free_sites,min_access_points)
    plan_path = recovery/'prepared.json'
    plan = prepare_locked(handoff,layout,pair,directory,recovery,verify_only=True,threads=threads,full_capacity=full_capacity,incremental_placement=incremental_placement,free_sites=free_sites,min_access_points=min_access_points,assignment_reader=reader)
    stages = {}
    finished = {}
    for side in ('official','research'):
        branch = recovery/side
        state = stages[side] = dict(verifiedThrough='prepared')
        if side=='official' and (branch/'shared-finish.json').is_file():
            binding,finish = shared_official_finish(recovery,plan,assignment_reader=reader)
            finished[side] = finish
            state.update(verifiedThrough='finish',receipt=binding['finish'],shared=ref(branch/'shared-finish.json'),
                         metrics=finish['metrics'],gds=finish['gds'])
            continue
        global_path = branch/'global-route.json'
        detail_path = branch/'detailed-route.json'
        finish_path = branch/'finish.json'
        if not global_path.exists():
            if detail_path.exists() or finish_path.exists():
                raise ValueError('Recovery lacks predecessor global route')
            continue
        record = read(global_path)
        attempt = checked(record['log']).parent
        if finished_route(plan_path,side,attempt,record['command'],record['timeoutSeconds'])!=record:
            raise ValueError('Collected global route differs from executed stage')
        state.update(verifiedThrough='global-route',receipt=ref(global_path))
        if not detail_path.exists():
            if finish_path.exists():
                raise ValueError('Recovery lacks predecessor detailed route')
            continue
        detail = detailed_route(recovery,side,None,record,verify_only=True)
        state.update(verifiedThrough='detailed-route',receipt=ref(detail_path))
        if finish_path.exists():
            finished[side] = finish_recovery(recovery,side,None,record,detail,verify_only=True)
            state.update(verifiedThrough='finish',receipt=ref(finish_path),
                         metrics=finished[side]['metrics'],gds=finished[side]['gds'])
    if publish and 'research' in finished and 'official' not in finished and 'sharedOfficialReadback' in plan:
        shared = shared_official_finish(recovery,plan,bind=True,assignment_reader=reader)
        if shared:
            binding,finish = shared
            finished['official'] = finish
            stages['official'].update(verifiedThrough='finish',receipt=binding['finish'],
                                      shared=ref(recovery/'official/shared-finish.json'),
                                      metrics=finish['metrics'],gds=finish['gds'])
    for side,state in stages.items():
        next_stage = {'prepared':'global-route','global-route':'detailed-route','detailed-route':'finish'}.get(state['verifiedThrough'])
        if next_stage == 'detailed-route':
            branch = recovery/side
            snapshot = completed_snapshot(branch)
            if snapshot:
                record = snapshot_detail_record(recovery,side,read(branch/'global-route.json'),snapshot)
                state['pendingSnapshotHandoff'] = dict(capture=record['snapshotCapture'],database=record['database'])
                continue
        if next_stage:
            attempt = latest_recovery_attempt(recovery/side,next_stage,plan['branches'][side])
            if attempt:
                state['latestAttempt'] = attempt
                config = plan['branches'][side]
                if (side == 'research' and next_stage == 'detailed-route' and attempt['status'] in ('failed','timeout')
                        and 'retryVerification' not in attempt and checkpoint_hook_supported(plan,config)):
                    branch = recovery/side
                    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(branch/'work/results')
                    source = branch/'global-route.json'
                    settings, checkpoint, database = select_access_checkpoint(
                        next_detail_attempt(branch),variant,plan_path,source,read(source))
                    state['nextPinAccess'] = dict(mode='resume' if checkpoint else 'recompute',database=database,
                                                  checkpoint=checkpoint,rejected=settings.get('rejectedCheckpoints',{}))
    observed = dict(plan=ref(plan_path),branches=stages)
    result = recovery/'paired-comparison.json'
    if publish and len(finished)==2:
        publish_comparison(recovery,comparison_record(recovery,plan,finished))
    if result.exists():
        if set(finished)!={'official','research'}:
            raise ValueError('Published recovery comparison lacks both verified finishes')
        expected = comparison_record(recovery,plan,finished)
        if read(result)!=expected:
            raise ValueError('Published recovery comparison differs from final reports')
        observed.update(comparison=ref(result),researchMinusOfficial=expected['researchMinusOfficial'])
    return observed


def await_detail_receipts(recovery, side):
    """Wait for a native branch writer and verify its outputs without issuing a route."""
    directory = recovery/side
    plan_path = recovery/'prepared.json'
    with branch_lock(recovery,side):
        if not (directory/'detailed-route.json').is_file():
            raise subprocess.SubprocessError(f'{side} detailed routing ended without a verified receipt')
        record = read(directory/'global-route.json')
        attempt = checked(record['log']).parent
        if record['plan'] != ref(plan_path) or finished_route(
                plan_path,side,attempt,record['command'],record['timeoutSeconds']) != record:
            raise ValueError('Global route differs from detailed routing handoff')
        detail = detailed_route(recovery,side,None,record,verify_only=True)
        return [record,detail]


def run_branches(root, recovery, report, selected, through, timeout, *, after_detail=False):
    if selected is None:
        for side, branch in report['branches'].items():
            print(side, shlex.join(branch['command']))
        return
    later = []
    if not after_detail and through in ('route', 'finish'):
        later.append(('detailed-route', detailed_route))
    if through == 'finish':
        later.append(('finish', finish_recovery))

    def advance(side, stages, receipts):
        for stage, run in stages:
            try:
                receipts.append(run(recovery, side, timeout, *receipts))
            except subprocess.TimeoutExpired as exc:
                return None, f'{side} {stage} timed out after {exc.timeout}s'
            except subprocess.CalledProcessError as exc:
                return None, f'{side} {stage} exited with code {exc.returncode}'
        return receipts, None

    sides = [side for side in report['branches'] if selected in (side,'both')]
    checkpoint = 'detailed-route.json' if after_detail else 'global-route.json'
    # With no recovery checkpoint, start the sampled design before rerouting
    # a shared reference. Its pin-access result determines the next recovery.
    sides.sort(key=lambda side: (not (recovery/side/checkpoint).is_file(),
                                 'sharedOfficialReadback' in report and side=='official'))
    failures = []
    outcomes = {}
    # Authenticate an assigned final control before entering a potentially long research route.
    if 'official' in sides and through=='finish' and 'sharedOfficialReadback' in report:
        shared = shared_official_finish(recovery,report,bind=True)
        if shared:
            outcomes['official'] = [shared[1]],None
            sides.remove('official')
    # Start the later stages as soon as that side's checkpoint is authenticated.
    # Its peer can spend hours in global routing or waiting for its route lock.
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = {}
        for position,side in enumerate(sides):
            if position and side=='official' and through=='finish' and 'sharedOfficialReadback' in report:
                # A control may finish while the research branch is in global routing.
                shared = shared_official_finish(recovery,report,bind=True)
                if shared:
                    outcomes[side] = [shared[1]],None
                    continue
            if after_detail:
                try:
                    receipts = await_detail_receipts(recovery,side)
                except subprocess.SubprocessError as error:
                    failures.append(str(error))
                    continue
            else:
                receipts, error = advance(side, [('global-route', run_routing)], [])
                if error:
                    failures.append(error)
                    continue
            if later:
                jobs[side] = pool.submit(advance,side,later,receipts)
            else:
                outcomes[side] = receipts, None
        outcomes.update({side:job.result() for side,job in jobs.items()})
    finished = {}
    for side,(receipts,error) in outcomes.items():
        if error:
            failures.append(error)
        elif through=='finish':
            finished[side]=receipts[-1]
    if failures:
        raise subprocess.SubprocessError('Routing recovery incomplete: '+', '.join(failures))
    if set(finished)=={'official','research'}:
        publish_comparison(recovery,comparison_record(recovery,report,finished))
    elif finished and (recovery/'research/finish.json').is_file() and (
            'sharedOfficialReadback' in report or any((recovery/'official'/name).is_file()
                                                     for name in ('finish.json','shared-finish.json'))):
        handoff, _, pairs = assigned_pairs(root)
        sample, = [row for row, _ in pairs if row['seed']==report['seed']]
        recovery_readback(root,read(checked(sample['design'])),sample['point'],report['seed'],handoff['library'],
                          publish=True,**recovery_settings(report))


def campaign_collection(root, selected, through):
    from contextlib import nullcontext
    from m02_campaign_workflow import collect_after_stage
    if selected and through=='finish' and os.environ.get('M02_PARENT_COLLECTS_RESULTS')!='1':
        campaign = checked(read(root/'sampled-ibex-floorplan.json')['design']).parent
        return collect_after_stage(campaign,True)
    return nullcontext()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('measurement_directory',type=Path)
    parser.add_argument('--seed',required=True,type=int)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--inspect',action='store_true',help='Verify both native route entries from existing attempts')
    actions.add_argument('--run',choices=('official','research','both'),help='Execute native stages for the selected branches')
    parser.add_argument('--through',choices=('grt','route','finish'),default='grt',help='Last stage to execute for each branch')
    parser.add_argument('--timeout',type=int,default=21600,help='Maximum seconds per native stage on each branch')
    parser.add_argument('--threads',type=int,choices=(1,4),default=1,help='Matched routing threads per branch, archived separately')
    parser.add_argument('--full-capacity',action='store_true',help='Use full nominal global-routing capacity on both branches; requires four threads')
    parser.add_argument('--incremental-placement',action='store_true',help='Use incremental detailed placement after both routing repairs on both branches')
    parser.add_argument('--free-sites',action='store_true',help='Seed off-grid repair cells into free sites on both branches')
    parser.add_argument('--new-buffers',action='store_true',help='Use the pre-repair clock tree to identify newly inserted cells for free-site placement')
    parser.add_argument('--complete-supplies',action='store_true',help='Connect and verify primary supply pins after all global-route repairs on both branches')
    parser.add_argument('--after-detail',action='store_true',help='Wait for the selected branch lock and finish only from verified detailed routing')
    parser.add_argument('--min-access-points',type=int,choices=(2,),help='Use two minimum access points in both native routing stages on both branches')
    options = parser.parse_args()
    if options.after_detail and (options.run not in ('research','official') or options.through!='finish'):
        parser.error('--after-detail requires one --run branch and --through finish')
    if options.complete_supplies and not options.new_buffers:
        parser.error('--complete-supplies requires --new-buffers')
    if options.new_buffers and not options.free_sites:
        parser.error('--new-buffers requires --free-sites')
    if options.free_sites and not (options.incremental_placement and options.full_capacity and options.threads==4):
        parser.error('--free-sites requires --threads 4 --full-capacity --incremental-placement')
    if options.through!='grt' and not options.run:
        parser.error('--through requires --run')
    if options.timeout <= 0:
        parser.error('--timeout must be positive')
    root = options.measurement_directory.resolve()
    free_sites = 'powered-buffers' if options.complete_supplies else 'new-buffers' if options.new_buffers else 'global-source' if options.free_sites else False
    report = prepare(root,options.seed,options.threads,options.full_capacity,options.incremental_placement,free_sites,options.min_access_points)
    recovery = recovery_path(pair_directory(root)/f'seed-{options.seed}',options.threads,options.full_capacity,options.incremental_placement,free_sites,options.min_access_points)
    if options.inspect:
        inspect_pair(recovery,report)
        parser.exit()
    try:
        with campaign_collection(root,options.run,options.through):
            run_branches(root,recovery,report,options.run,options.through,options.timeout,after_detail=options.after_detail)
    except subprocess.SubprocessError as exc:
        parser.exit(1,str(exc)+'\n')
