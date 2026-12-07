"""Publish both DFFs' recovery and removal measurements from one measured web selection."""
import argparse
import fcntl
import json
import os
import sys
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import load,read,ref
from m02_async_state_campaign import bind_coordinate,deliver
from m02_ibex_finish_from_floorplan import checked
from m02_release_state_liberty import export
from m02_stage_release_state_product import stage


def initial_pin_access(directory, checkpoint, liberty, threads):
    """Read the first full pin-access pass of the first global-routing attempt."""
    import re
    from m02_finish_replayed_pair import routing_log_lines, routing_progress, verify_routing_handoff
    log = directory/'grt-1.log'
    if not log.is_file():
        return None
    progress = routing_progress(log, current_pass=True)
    if progress.get('initialRestoredDatabase') or not progress.get('pinAccessStarted'):
        return None
    lines = routing_log_lines(log, progress, threads)
    start = '[INFO DRT-0165] Start pin access.'
    end = '[INFO DRT-0166] Complete pin access.'
    if start not in lines:
        return None
    first = lines.index(start)
    following = lines.index(start, first+1) if start in lines[first+1:] else len(lines)
    block = lines[first:following]
    if end not in block:
        return None
    durations = [int(m[1]) for line in block[block.index(end)+1:]
                 if (m := re.fullmatch(r'Took (\d+) seconds: pin_access(?: .+)?', line))]
    if not durations:
        return None
    counts = [int(m[1]) for line in block if (m := re.fullmatch(r'#unique  instances\s+= (\d+)', line))]
    if len(counts) != 1 or len(durations) != 1:
        raise ValueError('Ambiguous first global-routing pin-access pass')
    cts = load(checkpoint)
    results = directory/'work/results'/Path(cts['output']['path']).parent.relative_to(
        checked(cts['placement']).parent/'work/results')
    verify_routing_handoff(lines,results,'grt',liberty)
    return dict(attempt=log.name,bytesRead=progress['bytesRead'],prefixSha256=progress['prefixSha256'],
                uniqueInstances=counts[0],seconds=durations[0])


def prepare(release,qualification,acquire=False):
    web = read(qualification)
    if any(check['status']=='mismatch' for check in web['checks']):
        raise ValueError('Correct the web candidate mismatch before staging release measurements')
    library = load(web['library'])
    if library['coordinate']!=web['coordinate']:
        raise ValueError('Selection and parent library belong to different coordinates')
    root = release/'web-selected-event-power-v1'
    work = root/'release-state-probes'
    folder = root/'release-state-platform'/web['coordinate']/ref(qualification)['sha256']
    rows = {}
    for role in ('reset','set'):
        manifest = export(qualification,role,{'recovery','removal'},work,acquire=acquire)
        proof = read(manifest)
        if proof['qualification']!=ref(qualification) or set(proof['measurements'])!={'recovery','removal'}:
            raise ValueError('Missing selected release measurements')
        product = work/'products'/ref(manifest)['sha256']
        kernel = load(stage(manifest,product))
        if kernel['asyncRelease']['stateEvidence']!=ref(manifest):
            raise ValueError('Qualification differs from measured release export')
        rows[role] = dict(status='verified',qualification=ref(qualification),product=ref(product/'producer/manifest.json'))
    from m02_preflight_backend_state_views import verify as verify_backend
    verify_backend(qualification,[checked(rows[role]['product']).parent for role in ('reset','set')],
                   folder/'backend-preflight.json')
    return bind_coordinate(root,web['coordinate'],rows,checked(library['catalog']).parent,folder=folder)


def resume_release_catalog(release, catalog):
    plan = read(catalog)
    qualification = checked(plan['qualification'])
    web = read(qualification)
    library = load(web['library'])
    root = release/'web-selected-event-power-v1/release-state-platform'/web['coordinate']/ref(qualification)['sha256']
    if (catalog not in (root/'bound-catalog.json',root/'archived-latch-runtime/bound-catalog.json')
            or plan['coordinate']!=web['coordinate'] or plan['source']!=library['catalog']
            or checked(plan['recipe']).parent!=checked(plan['catalog']).parent):
        raise ValueError('Release catalog belongs to a different selection or recipe')
    archived = load(web['releaseReadback'])['cells']
    if set(plan['pair'])!=set(archived) or len(archived)!=2:
        raise ValueError('Release catalog does not bind the selected pair')
    for master,row in plan['pair'].items():
        req = load(row['template'])
        from m02_release_state_binding import resolve
        parent,state = resolve(req)
        if state is None or req['master']!=master or parent!=load(archived[master]['template']):
            raise ValueError('Release publication differs from web-selected parent')
        evidence = load(state['source'])
        if evidence['qualification']!=plan['qualification'] or set(evidence['measurements'])!={'recovery','removal'}:
            raise ValueError('Release catalog lacks the selected recovery and removal pair')
    return ref(catalog)


def selected_clock_candidate(release, catalog, qualification=None):
    from m02_dff_pair_to_web import confirm_candidate
    from m02_web_candidate_from_release import resolve_binding
    plan = read(catalog)
    roles = set()
    for row in plan['pair'].values():
        request = load(row['template'])
        if 'high' not in request.get('clockStateEvidence',{}):
            raise ValueError('Clock catalog must bind both measured high pulses')
        roles.add(request['asyncControl']['kind'])
    if roles!={'reset','set'} or len(plan['pair'])!=2:
        raise ValueError('Expected both selected DFFs')
    folder = catalog.parent
    qualify = qualification if qualification is not None else folder/'web/web-qualification.json'
    if qualification is None and not qualify.is_file():
        deliver(release,ref(catalog),'web')
    settings = resolve_binding(checked(plan['qualification']).parent,plan['coordinate'])
    web = confirm_candidate(qualify.parent,folder/'library',plan['coordinate'],settings)
    if any(check['status']=='mismatch' for check in web['checks']):
        if qualification is None:
            retries = sorted(folder.glob('web-*/web-qualification.json'))
            if len(retries)==1:
                return selected_clock_candidate(release,catalog,retries[0])
            if len(retries)>1:
                raise ValueError('Multiple requalifications exist; select one with --clock-qualification')
        raise ValueError('Selected clock candidate reports a mismatch')
    archive = load(web['releaseReadback'])
    if any(archive['cells'][master]['template']!=row['template'] for master,row in plan['pair'].items()):
        raise ValueError('Web candidate selected different DFFs from the clock catalog')
    if set(web.get('dffClockStateReplay',{}))!=set(plan['pair']) and not all(row['status']=='pass' for row in web['checks']):
        raise ValueError('Web qualification did not confirm both published clock measurements')
    if qualify!=qualify.parent/'web-qualification.json':
        raise ValueError('Expected the verified web-qualification.json file')
    return qualify


def paired_placement(backend, delivery):
    from m02_finish_replayed_pair import library_identity
    from m02_ibex_finish_from_floorplan import finish
    from m02_release_measured_libraries import next_attempt
    from m02_replay_paired_detail_place import replay
    from m02_selected_dff_state_campaign import publish

    physical = read(delivery)
    layout = checked(physical['floorplan'])
    inputs = load(physical['inputs'])
    point = inputs['coordinate']
    if (layout != (backend/(point+'-floorplan')/'floorplan.json').resolve() or
            load(physical['synthesis'])['inputs'] != physical['inputs'] or
            read(layout)['source'] != physical['synthesis'] or
            load(physical['delivery'])['candidate'] != physical['candidate']):
        raise ValueError('Candidate placement inputs differ from the delivered floorplan')
    source = backend/'ibex-comparison'
    finish(layout.parent,source,1800,through_resize=True)
    with (backend/'paired-placement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        manifest = backend/'delivery-paired-placement.json'
        if manifest.is_file():
            root = checked(read(manifest)['branches']['research']).parent.parent
            if root.parent != backend:
                raise ValueError('Stored placement belongs to another delivery')
        else:
            root = next_attempt(backend,point+'-row-placement')
            replay(backend,root,point,physical=source)
        identity = library_identity(root)
        branches = {side:ref(root/side/'placed.json') for side in ('official','research')}
        hook = ref(Path(__file__).with_name('m02_seed_detail_place.tcl').resolve())
        for side, binding in branches.items():
            placed = load(binding)
            source_inputs = load(placed['inputs'])
            log = checked(placed['readback'])
            if (source_inputs['branch']!=side or source_inputs['seedHook']!=hook or
                    log!=root/side/'check.log' or 'M02_REOPENED_LEGAL' not in log.read_text().splitlines()):
                raise ValueError('Branch lacks the matched placement check: '+side)
            checked(placed['constraints'])
        if (identity['researchViews']!=inputs['views'] or identity['libraryReceipt']!=inputs['receipt']
                or load(load(branches['research'])['inputs'])['inputs']['3_4_place_resized.odb']!=read(source/'resize.json')['output']):
            raise ValueError('Paired placement differs from the selected candidate')
        record = dict(candidate=physical['candidate'],floorplanDelivery=ref(delivery),
                      branches=branches,libraries=identity)
        if manifest.is_file():
            if read(manifest) != record:
                raise ValueError('Stored paired placement differs from the verified branches')
        else:
            publish(manifest,record)
        return manifest


def paired_clock_trees(placement, timeout):
    from m02_finish_replayed_pair import run_pair
    pair = read(placement)
    root = checked(pair['branches']['research']).parent.parent
    run_pair(root,through='cts',stage_timeout=timeout)
    run_pair(root,through='cts',pin_layer='met2',threads=4,stage_timeout=timeout)


def refresh_fixed_layouts(release):
    python = os.environ.get('M02_LAYOUT_PYTHON') or str(Path.home()/'autocellgen-integration-validation/venv/bin/python')
    subprocess.run([python, str(Path(__file__).with_name('m02_publish_fixed_layouts.py')), str(release)], check=True)


def finish_selected_pair(release, placement, timeout, full_capacity, clock_met2=False):
    # Keep the original implementation failure even if publishing partial results also fails.
    try:
        result = finish_pair(placement, timeout, full_capacity, lambda: refresh_fixed_layouts(release), clock_met2)
    except Exception:
        try:
            refresh_fixed_layouts(release)
        except Exception as error:
            print(f'Could not refresh partial fixed layouts: {error}', file=sys.stderr, flush=True)
        raise
    refresh_fixed_layouts(release)
    return result


def comparison_receipt(placement, full_capacity, clock_met2):
    if clock_met2:
        if not full_capacity:
            raise ValueError('Clock met2 requires full routing capacity')
        return placement.parent/'delivery-paired-comparison-full-capacity-clock-met2.json'
    return placement.parent/('delivery-paired-comparison-full-capacity.json' if full_capacity else 'delivery-paired-comparison.json')


def finish_pair(placement, timeout, full_capacity, refresh_partial, clock_met2=False):
    from m02_compare_finished_coordinate import verify_final_supplies
    from m02_finish_replayed_pair import fixed_routing_root, run_pair
    from m02_selected_dff_state_campaign import publish
    pair = checked(read(placement)['branches']['research']).parent.parent
    run_pair(pair,through='cts',stage_timeout=timeout)
    run_pair(pair,pin_layer='met2',threads=4,stage_timeout=timeout,full_capacity=full_capacity,clock_met2=clock_met2,refresh_partial=refresh_partial,reuse_congestion=True)
    routed = fixed_routing_root(pair,'met2',4,full_capacity,clock_met2)
    comparison = ref(routed/'comparison.json')
    report = load(comparison)
    if report['libraries']!=read(placement)['libraries']:
        raise ValueError('Paired finish differs from the selected placement libraries')
    supplies = {}
    for side in ('official','research'):
        metrics = load(report['branchPpa'][side])
        database = checked(load(metrics['geometry'])['database'])
        command = load(metrics['stage'])['command']
        executable, = [v.split('=',1)[1] for v in command if v.startswith('OPENROAD_EXE=')]
        supplies[side] = verify_final_supplies(database,executable)
    result = comparison_receipt(placement, full_capacity, clock_met2)
    publish(result,dict(candidate=read(placement)['candidate'],placement=ref(placement),
                        comparison=comparison,finalSupplies=supplies))
    return ref(result)


def add_routing_failure(status, routed, side, observation, clock_tree):
    from m02_finish_replayed_pair import latest_routing_progress
    directory = routed/side
    failed = observation
    if observation['attempt'] and 'failure' not in observation and not (directory/'ppa.json').is_file():
        failed = latest_routing_progress(routed,side,failures_only=True)
    if 'failure' in failed:
        error = failed['failure']
        key = 'routingFailure' if failed['attempt']==observation['attempt'] else 'previousRoutingFailure'
        status[key] = dict(stage=failed['stage'],attempt=failed['attempt'],type=error['type'],
                receipt=ref((directory/failed['attempt']).with_suffix('.failure.json')),
                resumeCheckpoint=failed['resumeCheckpoint'])
        if failed['stage']=='grt':
            from m02_paired_clock_rules import terminal_layer_congestion
            archived = load(status[key]['receipt'])
            log = checked(archived['log'])
            if log != directory/failed['attempt'] or archived['inputCheckpoint'] != clock_tree:
                raise ValueError('Global route failure belongs to another attempt or clock tree')
            if 'congestionMarkerReports' in failed:
                status[key]['congestionMarkerReports'] = failed['congestionMarkerReports']
            congestion = terminal_layer_congestion(log)
            if congestion:
                status[key]['congestion'] = congestion
        if 'seconds' in error:
            status[key]['seconds'] = error['seconds']


def selected_placement_plan(release, coordinate, through, full_capacity=False, clock_met2=False):
    from m02_paired_clock_rules import selected_checkpoint

    selected = selected_checkpoint(release,coordinate)
    delivery = checked(selected['delivery'])
    record = read(delivery)
    binding = record['binding']
    if (checked(binding)!=delivery.parent/'bound-catalog.json'
            or read(checked(binding))['coordinate']!=coordinate):
        raise ValueError('Physical delivery and catalog select different coordinates')
    if 'floorplan' in selected:
        physical = load(selected['floorplan'])
        from m02_release_measured_libraries import verify_floorplan_artifacts
        verify_floorplan_artifacts(checked(physical['floorplan']).parent,coordinate,
                                  checked(physical['synthesis']).parent,load(physical['inputs']))
    if through in ('ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison') and 'placement' in selected:
        pair = load(selected['placement'])
        if set(pair['branches'])!={'official','research'}:
            raise ValueError('Missing branch in delivered placement')
        for side, branch in pair['branches'].items():
            placed = load(branch)
            if load(placed['inputs'])['branch']!=side:
                raise ValueError('Placement belongs to another branch')
            checked(placed['constraints'])
            checked(placed['database'])
            checked(placed['readback'])
    stages = []
    if 'floorplan' not in selected:
        stages.append('ibex-floorplan')
    if through in ('ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison') and 'placement' not in selected:
        stages.append('ibex-paired-placement')
    if through=='ibex-paired-cts' and 'checkpoint' not in selected:
        stages.append(through)
    if through=='ibex-paired-comparison':
        from m02_finish_replayed_pair import fixed_routing_root
        if 'placement' not in selected:
            stages.extend(['ibex-paired-cts',through])
        else:
            placement = checked(selected['placement'])
            root = checked(pair['branches']['research']).parent.parent
            routed = fixed_routing_root(root,'met2',4,full_capacity,clock_met2)
            cts = routed/'checkpoint-both-cts.json'
            if cts.exists():
                clocks = read(cts)
                if (clocks['stage']!='cts' or clocks['branch']!='both' or clocks['libraries']!=pair['libraries']
                        or set(clocks['completed'])!=set(pair['branches'])):
                    raise ValueError('Clock tree was staged for another paired placement')
                for side, clock_receipt in clocks['completed'].items():
                    if checked(clock_receipt)!=routed/side/'cts.json' or load(clock_receipt)['placement']!=pair['branches'][side]:
                        raise ValueError('Clock tree belongs to another placement branch')
                from m02_finish_replayed_pair import latest_routing_progress
                from m02_compare_finished_coordinate import native_metrics
                branches = {}
                for side in pair['branches']:
                    directory = routed/side
                    observation = latest_routing_progress(routed,side)
                    status = dict(clockTree=clocks['completed'][side],lastRoutingAttempt=observation['attempt'])
                    access = initial_pin_access(directory, clocks['completed'][side],
                                                pair['libraries']['placedViews'][side]['liberty'], 4)
                    if access:
                        status['initialPinAccess'] = access
                    if observation['attempt']:
                        status['lastRoutingProgress'] = {key:value for key,value in observation.items()
                                                         if key not in ('failure','resumeCheckpoint')}
                    add_routing_failure(status, routed, side, observation, clocks['completed'][side])
                    if (directory/'ppa.json').is_file():
                        artifact = ref(directory/'ppa.json')
                        ppa = load(artifact)
                        final = load(ppa['stage'])
                        geometry = load(ppa['geometry'])
                        if (checked(ppa['stage'])!=directory/'finish.json' or ppa['branch']!=side
                                or ppa['coordinate']!=coordinate or checked(final['placement'])!=directory/'placed.json'
                                or final['placement']['sha256']!=pair['branches'][side]['sha256']
                                or checked(ppa['geometry'])!=directory/'gds-readback.json'
                                or checked(ppa['native'])!=directory/'native-finish.json'
                                or final['output']!=geometry['gds'] or not geometry['placementMatchesDatabase']
                                or ppa['metrics']!=native_metrics(load(ppa['native']))):
                            raise ValueError('Single-branch finish differs from selected placement')
                        checked(geometry['gds'])
                        checked(geometry['database'])
                        status['finalResult'] = dict(ppa=artifact,gds=geometry['gds'],metrics=ppa['metrics'])
                    branches[side] = status
                selected['routingBranches'] = branches
            else:
                from m02_finish_replayed_pair import fixed_routing_progress
                staged = {}
                for side, placement_ref in pair['branches'].items():
                    if (routed/side/'cts.json').is_file():
                        if checked(placement_ref) != root/side/'placed.json':
                            raise ValueError('Staged routing branch differs from selected placement')
                        observation = fixed_routing_progress(root, side, 'met2', 4, full_capacity, clock_met2)
                        status = {k:v for k,v in observation.items() if k not in ('failure','resumeCheckpoint')}
                        add_routing_failure(status, routed, side, observation, ref(routed/side/'cts.json'))
                        staged[side] = status
                if staged:
                    selected['stagedRoutingBranches'] = staged
                stages.append('ibex-paired-cts')
            result = comparison_receipt(placement, full_capacity, clock_met2)
            if result.is_file():
                delivery = read(result)
                comparison = load(delivery['comparison'])
                if (delivery['candidate']!=selected['candidate'] or delivery['placement']!=ref(placement)
                        or checked(delivery['comparison'])!=routed/'comparison.json'
                        or comparison['libraries']!=pair['libraries'] or stages):
                    raise ValueError('Final comparison belongs to another candidate or routing policy')
                from m02_compare_finished_coordinate import native_metrics
                for side in ('official','research'):
                    if checked(comparison['branchPpa'][side])!=routed/side/'ppa.json':
                        raise ValueError('Final metric receipt belongs to another physical run')
                    ppa = load(comparison['branchPpa'][side])
                    stream = load(ppa['geometry'])
                    checked(stream['gds'])
                    checked(stream['database'])
                    if (ppa['branch']!=side or ppa['coordinate']!=coordinate
                            or native_metrics(load(ppa['native']))!=ppa['metrics']
                            or ppa['metrics']!=comparison['metrics'][side]
                            or delivery['finalSupplies'][side]['database']!=stream['database']
                            or load(ppa['stage'])['output']!=stream['gds']):
                        raise ValueError('Final physical results differ on '+side)
                official,research = (comparison['metrics'][s] for s in ('official','research'))
                if comparison['researchMinusOfficial']!={k:v-official[k] for k,v in research.items()}:
                    raise ValueError('Published difference disagrees with the native final metrics')
                selected['comparison'] = ref(result)
            else:
                stages.append(through)
    return dict(selection=selected,binding=binding,remaining=stages)


def fixed_coordinate_batch(release, through, full_capacity, timeout, plan_only, clock_met2=False):
    snapshot = ref(release/'delivered-web-qualifications.json')
    plans, outcomes = {}, {}
    for key in ('h7-v095','h7-v105','h9-v095','h9-v105'):
        checked(snapshot)
        stage = 'preflight'
        command = None
        try:
            plan = selected_placement_plan(release,key,through,full_capacity,clock_met2)
            plans[key] = plan
            if plan_only:
                continue
            if not plan['remaining']:
                outcomes[key] = dict(status='previously-verified')
                continue
            checked(snapshot)
            stage = 'dispatch'
            command = [sys.executable,str(Path(__file__).resolve()),str(release),'--coordinate',key,'--through',through]
            if full_capacity:
                command.append('--full-capacity')
            if clock_met2:
                command.append('--clock-met2')
            if timeout is not None:
                command.extend(['--stage-timeout',str(timeout)])
            subprocess.run(command,stdout=sys.stderr,check=True)
            stage = 'readback'
            verified = selected_placement_plan(release,key,through,full_capacity,clock_met2)
            if verified['binding'] != plan['binding'] or verified['remaining']:
                raise ValueError('Incomplete fixed-coordinate delivery after execution: '+key)
            plans[key] = verified
            outcomes[key] = dict(status='verified')
        except (OSError,ValueError,KeyError,TypeError,subprocess.CalledProcessError) as error:
            outcome = dict(status='failed',stage=stage,error=str(error))
            if command:
                outcome['command'] = command
            if isinstance(error,subprocess.CalledProcessError):
                outcome['returncode'] = error.returncode
            outcomes[key] = outcome
            print(json.dumps(dict(coordinate=key,**outcome)),file=sys.stderr,flush=True)
    checked(snapshot)
    batch = dict(selection=snapshot,through=through,fullCapacity=full_capacity,coordinates=plans)
    if clock_met2:
        batch["clockRoutingLayers"] = "met2-met5"
    if outcomes:
        batch['outcomes'] = outcomes
    if through=='ibex-paired-comparison' and not plan_only:
        refresh_fixed_layouts(release)
    return batch


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('selection',type=Path,nargs='?',help='Web qualification or, with --after-clock-catalog, the bound clock catalog')
    parser.add_argument('--coordinate',choices=('h7-v095','h7-v105','h9-v095','h9-v105','all'),
                        help='Resume floorplan, placement, clock trees or paired finish for the currently delivered candidate')
    parser.add_argument('--plan',action='store_true',help='Show remaining stages for --coordinate without running implementation')
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument('--resume-release-catalog',action='store_true',help='Resume an existing bound release catalog at its library, web or Ibex stage')
    stage.add_argument('--after-clock-catalog',action='store_true',help='Complete clock library and web selection before measuring releases')
    stage.add_argument('--read-library-progress',action='store_true',help='Read the live eight-cell queue for a bound clock or release catalog')
    parser.add_argument('--clock-qualification',type=Path,help='Use a requalified web candidate for the same clock catalog and library')
    parser.add_argument('--acquire',action='store_true',help='Acquire missing endpoint runs and retain all verified runs')
    parser.add_argument('--through',choices=('catalog','library','web','ibex-inputs','ibex-floorplan','ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison','ibex-comparison'),default='ibex-inputs')
    parser.add_argument('--stage-timeout',type=int,metavar='SECONDS',
                        help='Override the per-stage time limit for clock-tree synthesis or a chip comparison')
    parser.add_argument('--full-capacity',action='store_true',help='Run both sides of the fixed Ibex comparison with full met1–met5 routing capacity')
    parser.add_argument('--clock-met2', action='store_true', help='Use met2–met5 clock routes for both full-capacity branches')
    args = parser.parse_args()
    if args.clock_met2 and not args.full_capacity:
        parser.error('--clock-met2 requires --full-capacity')
    if bool(args.coordinate)==bool(args.selection) or (args.plan and not args.coordinate):
        parser.error('Choose one selection path or --coordinate; --plan requires --coordinate')
    if args.coordinate and (args.through not in ('ibex-floorplan','ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison')
                            or args.acquire or args.clock_qualification or args.after_clock_catalog
                            or args.read_library_progress or args.resume_release_catalog):
        parser.error('--coordinate resumes a delivered candidate through a supported physical stage')
    if args.full_capacity and (args.through!='ibex-paired-comparison' or args.read_library_progress):
        parser.error('--full-capacity requires --through ibex-paired-comparison')
    if args.stage_timeout is not None and (args.stage_timeout<=0 or args.through not in ('ibex-comparison','ibex-paired-comparison','ibex-paired-cts')
                                           or args.read_library_progress):
        parser.error('--stage-timeout requires paired CTS or an Ibex comparison and a positive limit')
    if args.through in ('ibex-floorplan','ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison','ibex-comparison') and not args.read_library_progress:
        # Physical admission replays electrical measurements in this process and its floorplan worker.
        interpreter = Path(os.environ.get('M02_LIBCHARX_PYTHON') or Path.home()/'LibCharX/.venv/bin/python').absolute()
        if Path(sys.executable) != interpreter:
            os.execv(interpreter, [str(interpreter), *sys.argv])
    release = args.release.resolve()
    if args.coordinate:
        import json
        if args.coordinate=='all':
            batch = fixed_coordinate_batch(release,args.through,args.full_capacity,args.stage_timeout,args.plan,args.clock_met2)
            print(json.dumps(batch,indent=2))
            raise SystemExit(int(any(row['status']=='failed' for row in batch.get('outcomes',{}).values())))
        plan = selected_placement_plan(release,args.coordinate,args.through,args.full_capacity,args.clock_met2)
        print(json.dumps(plan,indent=2),flush=True)
        if args.plan or not plan['remaining']:
            if not args.plan and args.through=='ibex-paired-comparison':
                refresh_fixed_layouts(release)
            raise SystemExit(0)
        if 'floorplan' in plan['selection']:
            existing = checked(plan['selection']['floorplan'])
            if 'ibex-paired-placement' in plan['remaining']:
                placement = paired_placement(existing.parent,existing)
            else:
                placement = checked(plan['selection']['placement'])
            if args.through=='ibex-paired-cts':
                paired_clock_trees(placement,args.stage_timeout)
            if args.through=='ibex-paired-comparison':
                finish_selected_pair(release,placement,args.stage_timeout,args.full_capacity,args.clock_met2)
            verified = selected_placement_plan(release,args.coordinate,args.through,args.full_capacity,args.clock_met2)
            if verified['remaining'] or verified['binding']!=plan['binding']:
                raise ValueError('Paired placement no longer matches the requested selection')
            print(verified['selection'].get('comparison') or verified['selection'].get('checkpoint') or verified['selection']['placement'],flush=True)
            raise SystemExit(0)
        selection = checked(plan['binding'])
        args.resume_release_catalog = True
    else:
        selection = args.selection.resolve()
    if args.read_library_progress:
        if args.acquire or args.clock_qualification:
            parser.error('Read-only progress uses only the bound catalog')
        from m02_release_measured_libraries import construct
        plan = read(selection)
        root = release/'web-selected-event-power-v1'
        if (selection.name!='bound-catalog.json' or not any(
                (root/stage/plan['coordinate']) in selection.parents
                for stage in ('clock-state-platform','release-state-platform','async-state-platform'))):
            parser.error('Select a bound catalog under this release coordinate')
        library = selection.parent/'library'
        queue = read(library/'coordinate-queue.json')
        if any(plan[key]!=queue[key] for key in ('coordinate','catalog','recipe')):
            parser.error('Library queue belongs to a different catalog or recipe')
        construct(plan['coordinate'],checked(plan['catalog']).parent,library,read_progress=True)
        raise SystemExit(0)
    if args.clock_qualification and not args.after_clock_catalog:
        parser.error('--clock-qualification requires --after-clock-catalog')
    retry = args.clock_qualification.resolve() if args.clock_qualification else None
    if args.resume_release_catalog:
        if args.acquire:
            parser.error('A bound catalog already contains the acquired measurements')
        binding = resume_release_catalog(release,selection)
    else:
        qualification = selected_clock_candidate(release,selection,retry) if args.after_clock_catalog else selection
        binding = prepare(release,qualification,args.acquire)
    print(binding,flush=True)
    if args.through in ('ibex-floorplan','ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison','ibex-comparison'):
        from m02_async_state_campaign import async_ibex_qualification
        from m02_release_measured_libraries import synthesize_point
        from m02_selected_dff_state_campaign import publish
        folder = checked(binding).parent
        web = read(async_ibex_qualification(release,binding))
        delivery = ref(folder/'delivery-ibex-inputs.json')
        inputs = load(load(delivery)['ibexPulseReadback'])['inputs']
        prepared = checked(inputs)
        from m02_placement_stream import fixed_seven_track, prepare as prepare_stream
        backend = folder
        if fixed_seven_track(folder/'library'):
            stream = prepare_stream(folder/'library')
            backend = folder/('ibex-stream-'+stream['stream']['sha256'])
            backend.mkdir(exist_ok=True)
        physical = synthesize_point(backend,web['coordinate'],folder/'library',
                                   bool(read(prepared)['bufferDomain']),delivered_inputs=prepared)
        checked(inputs)
        checked(delivery)
        receipt = backend/'delivery-ibex-floorplan.json'
        publish(receipt,dict(candidate=web['candidate'],delivery=delivery,**physical))
        print(ref(receipt),flush=True)
        if args.through in ('ibex-paired-placement','ibex-paired-cts','ibex-paired-comparison'):
            placement = paired_placement(backend,receipt)
            print(ref(placement),flush=True)
            if args.through=='ibex-paired-cts':
                paired_clock_trees(placement,args.stage_timeout)
            if args.through=='ibex-paired-comparison':
                print(finish_selected_pair(release,placement,args.stage_timeout,args.full_capacity,args.clock_met2),flush=True)
        if args.through=='ibex-comparison':
            from m02_compare_finished_coordinate import compare, fixed_reference
            from m02_ibex_finish_from_floorplan import finish
            layout = checked(physical['floorplan'])
            output = backend/'ibex-comparison'
            publish(backend/'official-comparison-input.json',dict(candidate=web['candidate'],inputs=physical['inputs'],
                    **fixed_reference(read(checked(physical['inputs'])))))
            finish(layout.parent,output,args.stage_timeout or 6*3600)
            result = compare(output)
            if load(result['treatment'])['floorplan']!=physical['floorplan']:
                raise ValueError('Finished Ibex comparison belongs to a different floorplan')
            publish(output/'paired-comparison.json',result)
            comparison = backend/'delivery-ibex-comparison.json'
            publish(comparison,dict(candidate=web['candidate'],floorplanDelivery=ref(receipt),
                                    comparison=ref(output/'paired-comparison.json')))
            print(ref(comparison),flush=True)
        if args.coordinate:
            verified = selected_placement_plan(release,args.coordinate,args.through,args.full_capacity,args.clock_met2)
            if verified['remaining'] or verified['binding']!=plan['binding']:
                raise ValueError('Physical delivery no longer matches the requested selection')
    elif args.through!='catalog':
        print(deliver(release,binding,args.through),flush=True)
