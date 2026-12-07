"""Run the sampled Ibex global routing policy on a verified aligned CTS copy."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import tempfile

from m02_finish_replayed_pair import (branch_seed_evidence, finish_library_inputs, native_metrics, checked, copy_checkpoint, read, ref, routing_command,
    routing_log_lines, routing_progress, run_stage, save, supply_counts, verify_cts_constraints,
    verify_guides, verify_routing_handoff)


def attempts(comparison, side, *, congestion=False):
    from m02_sampled_routing_recovery import find_router
    branch = read(comparison)['branches'][side]
    binding = ref(comparison)
    rows = []
    for path in sorted((comparison.parent/side).glob('global-route-*/inputs.json')):
        record = read(path)
        if record['comparison'] != binding or record['branch'] != side or record['aligned'] != branch['alignedDatabase']:
            raise ValueError('Global route belongs to a different comparison or input database')
        directory = path.parent
        if directory.parent != checked(branch['alignedDatabase']).parent:
            raise ValueError('Unexpected aligned route directory')
        row = dict(inputs=ref(path))
        rows.append(row)
        command = record['command']
        original = checked(record['originalRouting'])
        cts = checked(branch['cts'])
        policy = read(original)
        policy = policy.get('inputs',policy)
        expected = [arg if arg != 'WORK_HOME='+str(cts.parent/'work') else 'WORK_HOME='+str(directory/'work')
                    for arg in policy['command']]
        if (original.parent != cts.parent or policy['clockDatabase'] != branch['database']
                or command != expected or command[-1] != 'do-grt'):
            raise ValueError('Aligned route differs from recorded native routing policy')
        args = dict(arg.split('=',1) for arg in command if '=' in arg)
        if args['WORK_HOME'] != str(directory/'work') or ref(Path(args['OPENROAD_EXE'])) != branch['executable']:
            raise ValueError('Routing process identity differs from the aligned branch')
        variant = checked(branch['database']).parent.relative_to(checked(branch['cts']).parent/'work/results')
        metrics = directory/'work/logs'/variant/'5_1_grt.json'
        worker = find_router(Path(args['OPENROAD_EXE']),args['NUM_CORES'],'global_route.tcl',metrics)
        log = directory/'run.log'
        if log.exists():
            row['progress'] = routing_progress(log,current_pass=True)
            if congestion and row['progress'].get('globalCongestion'):
                from m02_sampled_routing_recovery import congestion_snapshots, first_routing_resources
                import shlex
                lines = routing_log_lines(log,row['progress'],int(args['NUM_CORES']))
                base = directory/'work/reports'/variant/'congestion.rpt'
                calls = [shlex.split(line) for line in lines if line.startswith('global_route -congestion_report_file ')]
                if len(calls)!=1 or calls[0][2] != str(base):
                    raise ValueError('Congestion reports belong to another native routing command')
                reports, overlap = congestion_snapshots(base.parent,track_locations=True,include_hotspots=True)
                row['congestion'] = dict(reports=reports,overlap=overlap,resources=first_routing_resources(lines))

        if worker:
            row['worker'] = worker
            row['state'] = 'routing'
        elif (directory/'result.json').exists():
            result = read(directory/'result.json')
            if result['inputs'] != ref(path) or checked(result['log']) != log:
                raise ValueError('Global route outcome differs from its attempt')
            row.update(state=result['status'],result=ref(directory/'result.json'))
            if result['status']=='failed':
                row['error'] = result['error']
            if result['status']=='global-route-verified':
                results = directory/'work/results'/variant
                db = checked(result['database'])
                if (db != results/'5_1_grt.odb'
                        or result['guides']['guideSha256'] != ref(results/'route.guide')['sha256']
                        or result['supplies'] != supply_counts(log,require_grid=True)):
                    raise ValueError('Saved aligned global route has inconsistent outputs')
        else:
            row['state'] = 'no-native-worker-observed'
    receipt = comparison.parent/side/'identical-finish.json'
    if receipt.exists():
        saved = read(receipt)
        stage = checked(branch['cts'])
        hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
        expected_command = routing_command(read(stage)['command'][:-2],['do-grt'],hook)
        expected = identical_finish(comparison,side,stage,checked(branch['alignedDatabase']),
                                    checked(saved['clockConstraints']),saved['supplyContacts'],expected_command)
        if saved != expected:
            raise ValueError('Reused final result differs from its aligned inputs')
        rows.append(dict(state='reused-identical-finish',result=ref(receipt),gds=saved['gds'],metrics=saved['metrics']))
    return rows


def route(comparison, side, timeout, supplemental=None):
    if timeout < 1:
        raise ValueError('Expected a positive routing timeout')
    lock = comparison.parent/side/'aligned-route.lock'
    with lock.open('a') as handle:
        try:
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps(dict(state='already-scheduled',attempts=attempts(comparison,side))),flush=True)
            return
        existing = attempts(comparison,side)
        if any(row['state'] in ('routing','global-route-verified','reused-identical-finish') for row in existing):
            print(json.dumps(existing,indent=2),flush=True)
            return
        run_attempt(comparison,side,timeout,supplemental)


def resume_pair(comparison, manifest, *, execute, timeout):
    """Continue one selected alignment without replacing a live or failed native attempt."""
    snapshot = read(comparison)
    placement = read(manifest)
    if (comparison.name != 'comparison.json' or comparison.parent.parent != manifest.parent
            or not comparison.parent.match('paired-alignment-*') or snapshot['placement'] != ref(manifest)
            or (snapshot['point'],snapshot['seed']) != (placement['point'],placement['seed'])):
        raise ValueError('Requested alignment belongs to another sampled placement')
    official = snapshot['branches']['official']
    if official['database']['sha256'] != official['alignedDatabase']['sha256']:
        raise ValueError('Independent official routing is required for changed official geometry')
    if not (checked(official['cts']).parent/'ppa.json').is_file():
        raise ValueError('Original official placement has no final metrics for reuse')
    supplemental = None
    if any('supplyContacts' not in branch for branch in snapshot['branches'].values()):
        candidates = [p for p in comparison.parent.glob('supply-verification-*/readback.json')
                      if read(p)['alignment'] == ref(comparison)]
        if len(candidates) != 1:
            raise ValueError('Expected one matching legacy supply readback')
        supplemental, = candidates
    def state():
        return {side:attempts(comparison,side,congestion=not execute) for side in ('official','research')}
    def next_stage(rows):
        if not any(r['state']=='reused-identical-finish' for r in rows['official']):
            return 'verify-official-finish'
        if not rows['research']:
            return 'start-research-global-route'
        active = [r for r in rows['research'] if r['state'] in ('routing','global-route-verified')]
        if len(active)>1:
            raise ValueError('Ambiguous research global routing attempts')
        if not active:
            return 'inspect-research-attempt'
        row, = active
        if row['state']=='routing':
            return 'wait-for-research-global-route'
        directory = checked(row['inputs']).parent
        if (directory/'paired-finish.json').is_file():
            return 'verify-final-pair'
        return 'finish' if (directory/'detail-result.json').is_file() else 'detail-route'
    rows = state()
    action = next_stage(rows)
    if execute:
        if action == 'verify-official-finish':
            route(comparison,'official',timeout,supplemental)
            rows = state()
            action = next_stage(rows)
            if action == 'verify-official-finish':
                raise ValueError('Official finish has no verified reuse receipt')
        if action == 'start-research-global-route':
            route(comparison,'research',timeout,supplemental)
            rows = state()
            action = next_stage(rows)
        if action not in ('wait-for-research-global-route','detail-route','finish','verify-final-pair'):
            raise ValueError('No verified or active research route to resume: '+action)
        row, = [r for r in rows['research'] if r['state'] in ('routing','global-route-verified')]
        attempt = checked(row['inputs']).parent
        from m02_aligned_detail_route import run
        run(comparison,attempt,timeout,timeout,through='finish')
        return dict(comparison=ref(comparison),pairedFinish=ref(attempt/'paired-finish.json'))
    return dict(comparison=ref(comparison),nextStage=action,routing=rows)


def identical_finish(comparison, side, stage, aligned, constraints, rail_ref, command):
    branch = read(comparison)['branches'][side]
    directory = stage.parent
    source = checked(branch['database'])
    if ref(aligned)['sha256'] != ref(source)['sha256']:
        raise ValueError('Aligned database differs from original finished input')
    grt,detail,finish,ppa = [read(directory/(name+'.json')) for name in ('grt','route','finish','ppa')]
    snapshot = read(comparison)
    clock = read(directory/'clock-readback.json')
    supplied = read(checked(rail_ref))
    placement = read(checked(snapshot['placement']))
    if (checked(placement['branches'][side]) != directory/'placed.json'
            or read(stage)['output'] != branch['database'] or stage != checked(branch['cts'])
            or ref(aligned) != branch['alignedDatabase'] or clock['database'] != branch['database']
            or ref(constraints) != clock['constraints'] or supplied['branch'] != side
            or supplied['database'] != ref(aligned) or not supplied['measurement']['passed']
            or supplied['measurement']['checkedPins'] != 2*branch['instances']):
        raise ValueError('Clock or supply evidence differs from aligned branch')
    settings = [read(checked(row['cts']).parent/'resolved-comparison-inputs.json') for row in snapshot['branches'].values()]
    if len(settings)!=2 or settings[0]!=settings[1] or settings[0]['seed']!=snapshot['seed']:
        raise ValueError('Different paired implementation settings')
    if grt['command'] != command or grt['clockDatabase'] != ref(source):
        raise ValueError('Official global routing input or command changed')
    stages = (grt,detail,finish)
    if any(record['placement'] != ref(directory/'placed.json') for record in stages):
        raise ValueError('Different placement in saved finish')
    if detail['globalRoute']!=grt['output'] or finish['routedDatabase']!=detail['output']:
        raise ValueError('Broken global-to-detailed routing or final stream link')
    work = directory/'work'
    results = source.parent
    variant = results.relative_to(work/'results')
    if [checked(record['output']) for record in stages] != [
            results/name for name in ('5_1_grt.odb','5_2_route.odb','6_final.gds')]:
        raise ValueError('Routing products belong to another finish')
    config = dict(arg.split('=',1) for arg in command if '=' in arg)
    views = ppa['libraryInputs']['views']
    for step,name in [('grt','5_1_grt.log'),('route','5_2_route.log')]:
        log = work/'logs'/variant/name
        lines = routing_log_lines(log,routing_progress(log),int(config['NUM_CORES']))
        verify_routing_handoff(lines,results,step,views['liberty'])
    checked(detail['routeGuides'])
    archive = checked(ppa['native'])
    geom = checked(ppa['geometry'])
    geometry = read(geom)
    if (archive != directory/'native-finish.json' or geom != directory/'gds-readback.json'
            or ppa['branch']!=side or checked(ppa['stage']) != directory/'finish.json'
            or geometry['gds']!=finish['output'] or not geometry['placementMatchesDatabase']
            or checked(geometry['database']) != results/'6_final.odb'):
        raise ValueError('Final GDS or metrics belong to another branch')
    metrics = native_metrics(read(archive))
    if (metrics != ppa['metrics'] or metrics['routerDrcCount'] != 0
            or finish_library_inputs(finish['command'],views,work,variant.name)!=ppa['libraryInputs']):
        raise ValueError('Native PPA or final library inputs differ')
    seeds = branch_seed_evidence(directory,work,variant)
    if seeds!=read(directory/'native-seeds.json') or seeds['seed']!=read(comparison)['seed']:
        raise ValueError('Seed differs from the paired alignment')
    return dict(comparison=ref(comparison),branch=side,originalInput=ref(source),alignedInput=ref(aligned),
                clockConstraints=ref(constraints),supplyContacts=rail_ref,stages=[
                    ref(directory/(name+'.json')) for name in ('grt','route','finish')],
                ppa=ref(directory/'ppa.json'),metrics=metrics,gds=finish['output'],nativeSeeds=ref(directory/'native-seeds.json'))


def run_attempt(comparison, side, timeout, supplemental=None):
    pair = read(comparison)
    branch = pair['branches'][side]
    placement = read(checked(pair['placement']))
    placed = checked(placement['branches'][side])
    stage = checked(branch['cts'])
    cts = read(stage)
    source = checked(cts['output'])
    aligned = checked(branch['alignedDatabase'])
    if (stage.parent != placed.parent or cts['placement'] != ref(placed)
            or branch['database'] != cts['output'] or aligned != comparison.parent/side/'aligned.odb'):
        raise ValueError('Aligned database belongs to a different placement')
    if supplemental:
        supply = read(supplemental)
        if supply['alignment'] != ref(comparison):
            raise ValueError('Supply receipt belongs to a different alignment')
        rail_ref = supply['branches'][side]
    else:
        rail_ref = branch['supplyContacts']
    rails = read(checked(rail_ref))
    if (rails['database'] != ref(aligned) or rails['branch'] != side or not rails['measurement']['passed']
            or rails['measurement']['checkedPins'] != 2 * branch['instances']):
        raise ValueError('Supply checks incomplete on aligned database')
    original = stage.parent
    clocks = read(original/'clock-readback.json')
    constraints = checked(clocks['constraints'])
    if clocks['database'] != cts['output'] or constraints != source.with_suffix('.sdc'):
        raise ValueError('Clock readback belongs to a different checkpoint')
    verify_cts_constraints(checked(read(placed)['constraints']),constraints)
    base = cts['command']
    if base[-2:] != ['run','do-4_cts']:
        raise ValueError('Expected native CTS command')
    work_arg = 'WORK_HOME='+str(original/'work')
    if base.count(work_arg) != 1:
        raise ValueError('Original CTS work directory differs')
    hook = Path(__file__).with_name('m02_pre_grt_supplies.tcl').resolve()
    expected = routing_command(base[:-2],['do-grt'],hook)
    receipts = [original/'grt.json', *sorted(original.glob('grt-*.failure.json'))]
    for path in receipts:
        if path.is_file():
            record = read(path)
            policy = record.get('inputs',record)
            if (policy['command']==expected and policy['clockDatabase']==cts['output']
                    and policy['supplyHook']==ref(hook) and policy['placement']==ref(placed)):
                break
    else:
        raise ValueError('No matching original global-routing policy')
    if side=='official' and branch['alignedDatabase']['sha256']==branch['database']['sha256'] and (original/'ppa.json').is_file():
        record = identical_finish(comparison,side,stage,aligned,constraints,rail_ref,expected)
        receipt = aligned.parent/'identical-finish.json'
        if receipt.exists() and read(receipt)!=record:
            raise ValueError('Existing identical finish evidence changed')
        if not receipt.exists():
            save(receipt,record)
        print(json.dumps(dict(state='reused-identical-finish',receipt=ref(receipt)),indent=2),flush=True)
        return
    output = Path(tempfile.mkdtemp(prefix='global-route-',dir=aligned.parent))
    work = output/'work'
    variant = source.parent.relative_to(original/'work/results')
    results = work/'results'/variant
    results.mkdir(parents=True)
    copy_checkpoint(aligned,results/source.name)
    copy_checkpoint(constraints,results/constraints.name)
    command = ['WORK_HOME='+str(work) if arg==work_arg else arg for arg in expected]
    save(output/'inputs.json',dict(comparison=ref(comparison),branch=side,originalRouting=ref(path),
        supplyContacts=rail_ref,aligned=ref(aligned),constraints=ref(constraints),command=command,timeoutSeconds=timeout))
    print(output,flush=True)
    env = dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH'])
    log = output/'run.log'
    try:
        run_stage(command,env,log,timeout)
        native = work/'logs'/variant/'5_1_grt.log'
        args = dict(arg.split('=',1) for arg in command if '=' in arg)
        verify_routing_handoff(routing_log_lines(native,routing_progress(native),int(args['NUM_CORES'])),
                               results,'grt',ref(Path(args['LIB_FILES'])))
        db = results/'5_1_grt.odb'
        guides = verify_guides(db,results/'route.guide',str(checked(branch['executable'])))
        outcome = dict(status='global-route-verified',database=ref(db),guides=guides,supplies=supply_counts(log,require_grid=True))
    except Exception as exc:
        save(output/'result.json',dict(status='failed',error=str(exc),inputs=ref(output/'inputs.json'),log=ref(log)))
        raise
    save(output/'result.json',dict(**outcome,inputs=ref(output/'inputs.json'),log=ref(log)))


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('comparison',type=Path)
    cli.add_argument('side',choices=('official','research'))
    cli.add_argument('--supplemental',type=Path)
    cli.add_argument('--timeout',type=int,default=1800)
    a = cli.parse_args()
    route(a.comparison.resolve(strict=True),a.side,a.timeout,a.supplemental)
