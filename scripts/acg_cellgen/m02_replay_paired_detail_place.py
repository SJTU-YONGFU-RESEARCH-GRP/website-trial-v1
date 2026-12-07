"""Replay native detailed placement with the same row initialization in both Ibex branches."""
import argparse
import os
from pathlib import Path
import shutil

from m02_compare_finished_coordinate import CONTROL
from m02_ibex_finish_from_floorplan import paired_settings, checked, run_stage, save
from m02_7t_dff_catalog import read, ref


def replay(release, out, point, *, physical=None):
    layout = read((release/(point+'-floorplan')/'floorplan.json'))
    synth = checked(layout['source'])
    inputs = read(checked(read(synth)['inputs']))
    settings,pair = paired_settings(inputs)
    official = read(CONTROL/'receipt.json')['branches']['reference']
    request = read(checked(pair['reference']))
    hook = Path(__file__).resolve().with_name('m02_seed_detail_place.tcl')
    out.mkdir()
    native,stage = placement_script(out,request['flowSource'])
    for branch in ('official','research'):
        directory = out/branch
        directory.mkdir()
        if branch == 'official':
            upstream = Path(official['outputDir'])
            variables = dict(request['makeVariables'])
            source = upstream/'work'
            variant = Path(request['platform'])/request['designNickname']/'scan'
            locked = upstream/'locked-bin'
        else:
            physical = physical or release/(point+'-paired-physical')
            if read(physical/'pair-settings.json') != dict(pair,resolved=settings):
                raise ValueError('Upstream research placement used different settings')
            variables = dict(s.split('=',1) for s in layout['command'] if '=' in s)
            source = physical/'work'
            variant = checked(layout['database']).parent.relative_to(synth.parent/'work/results')
            locked = synth.parent/'locked-bin'
        place_branch(branch,directory,source,variant,variables,locked,request,settings,pair,hook,native,stage,240)


def placement_script(out, flow):
    native = Path(flow)/'scripts/detail_place.tcl'
    body = native.read_text()
    operation = '  log_cmd detailed_placement {*}$dpl_args'
    if body.count(operation) != 1:
        raise ValueError('Native placement entry changed')
    # A legal initialization needs no further cell moves at this step. Keep the
    # native optimization, final checks, timing reports, ODB and SDC writers.
    stage = out/'detail-place.tcl'
    content = body.replace(operation, '''  if {[catch {check_placement}]} {
    log_cmd detailed_placement {*}$dpl_args
  } else {
    puts "M02_ACCEPTED_LEGAL_SEED"
  }''')
    if stage.exists():
        if stage.read_text()!=content:
            raise ValueError('Stored detailed placement stage changed')
    else:
        stage.write_text(content)
    return native,stage


def place_branch(branch,directory,source,variant,variables,locked,request,settings,pair,hook,native,stage,timeout):
    work = directory/'work'
    results = work/'results'/variant
    results.mkdir(parents=True)
    checkpoints = {}
    for name in ('3_4_place_resized.odb','2_floorplan.sdc'):
        original = source/'results'/variant/name
        target = results/name
        shutil.copy2(original,target)
        checkpoints[name] = ref(original)
        if checkpoints[name]['sha256'] != ref(target)['sha256']:
            raise ValueError('Checkpoint copy changed')
    variables.update(settings,WORK_HOME=str(work),FLOW_VARIANT=variant.name,PRE_DETAIL_PLACE_TCL=str(hook),
                     DETAIL_PLACEMENT_ARGS='-incremental',NUM_CORES='1',ENABLE_DPO='0',RUN_SCRIPT=str(stage),RUN_LOG_NAME_STEM='3_5_place_dp')
    command = [request['makeExecutable']['path'],'--no-print-directory','-C',request['flowSource'],
               *(k+'='+str(v) for k,v in sorted(variables.items())),'run','do-3_place']
    record = dict(branch=branch,inputs=checkpoints,settings=pair,seedHook=ref(hook),nativeStage=ref(native),placementStage=ref(stage),command=command)
    save(directory/'inputs.json',record)
    env = dict(os.environ,PATH=str(locked)+os.pathsep+os.environ['PATH'])
    run_stage(command,env,directory/'place.log',timeout)
    database = results/'3_place.odb'
    audit = directory/'check.tcl'
    audit.write_text('read_db {'+str(database)+'}\ncheck_placement\nputs "M02_REOPENED_LEGAL"\nexit\n')
    checklog = directory/'check.log'
    run_stage([variables['OPENROAD_EXE'],'-no_init','-threads','1','-exit',str(audit)],env,checklog,60)
    if 'M02_REOPENED_LEGAL' not in checklog.read_text() or 'M02_ROW_SEED' not in (directory/'place.log').read_text():
        raise ValueError('Native placement proof missing')
    save(directory/'placed.json',dict(inputs=ref(directory/'inputs.json'),database=ref(database),
                                    constraints=ref(results/'3_place.sdc'),readback=ref(checklog)))

def sampled_routing_progress(directory, handoff, seed):
    from m02_finish_replayed_pair import latest_routing_progress
    root = (directory/'sampled-row-placement').resolve()
    manifest = root/'paired-placement.json'
    if not manifest.is_file():
        return None
    row = read(manifest)
    if (row['point'],row['seed'],row['floorplan']) != (handoff['point'],seed,handoff['floorplan']):
        raise ValueError('Paired routing progress belongs to another floorplan or seed')
    branches = {}
    for side in ('research','official'):
        receipt = checked(row['branches'][side]).resolve()
        attempt = receipt.parent
        if (receipt.name != 'placed.json' or not attempt.name.startswith('attempt-')
                or attempt.parent != root/side):
            raise ValueError('Unexpected placement attempt for '+side)
        progress = latest_routing_progress(root,side,directory=attempt)
        branches[side] = progress
        stage = progress.get('stage')
        if stage is None and (attempt/'cts.json').is_file():
            stage = progress['stage'] = 'cts'
        if stage and 'failure' not in progress and (attempt/(stage+'.json')).is_file():
            checkpoint = attempt/(stage+'.json')
            record = read(checkpoint)
            placed = read(receipt)
            expected = Path(placed['database']['path']).with_name(
                {'cts':'4_cts.odb','grt':'5_1_grt.odb','route':'5_2_route.odb'}[stage])
            if record['placement'] != row['branches'][side] or checked(record['output']) != expected:
                raise ValueError('Routing checkpoint differs from sampled placement for '+side)
            progress['completedCheckpoint'] = ref(checkpoint)
        elif stage in ('grt','route') and 'failure' not in progress:
            from m02_sampled_routing_recovery import find_router
            placed = read(receipt)
            inputs = read(checked(placed['inputs']))
            variables = dict(arg.split('=',1) for arg in inputs['command'] if '=' in arg)
            work = attempt/'work'
            variant = Path(placed['database']['path']).parent.relative_to(work/'results')
            script,metrics = (('global_route.tcl','5_1_grt.json') if stage=='grt'
                              else ('detail_route.tcl','5_2_route.json'))
            worker = find_router(Path(variables['OPENROAD_EXE']),variables['NUM_CORES'],script,
                                 work/'logs'/variant/metrics,attempt_log=attempt/progress['attempt'])
            if worker:
                progress['worker'] = worker
        if stage == 'route' and 'completedCheckpoint' in progress and (attempt/'ppa.json').is_file():
            from m02_compare_finished_coordinate import native_metrics
            ppa = read(attempt/'ppa.json')
            stage_file = attempt/'finish.json'
            native_file = attempt/'native-finish.json'
            geometry_file = attempt/'gds-readback.json'
            if (ppa['branch'] != side or ppa['stage'] != ref(stage_file)
                    or ppa['native'] != ref(native_file) or ppa['geometry'] != ref(geometry_file)):
                raise ValueError('Final PPA belongs to another sampled branch')
            final = read(stage_file)
            geometry = read(geometry_file)
            native = read(native_file)
            products = expected.parent
            if (final['placement'] != row['branches'][side] or final['routedDatabase'] != record['output']
                    or final['output'] != geometry['gds'] or not geometry['placementMatchesDatabase']
                    or checked(final['output']) != products/'6_final.gds'
                    or checked(geometry['database']) != products/'6_final.odb'
                    or Path(native['work']) != attempt/'work'
                    or Path(native['work'])/'results'/native['variant'] != products):
                raise ValueError('Sampled final geometry differs from the routed placement')
            metrics = native_metrics(native)
            if metrics != ppa['metrics']:
                raise ValueError('Sampled final PPA differs from native reports')
            progress['finalResult'] = dict(stage=ref(stage_file), gds=final['output'],
                                           ppa=ref(attempt/'ppa.json'), metrics=metrics)
    return dict(placement=ref(manifest),branches=branches)


def finished_sampled_comparison(root, handoff, seed, *, publish=False):
    from m02_architecture_doe import pair_directory, publish_baseline_comparison
    from m02_finish_replayed_pair import run_stages, require_finished_branches
    paired_root = (pair_directory(root,handoff)/f'seed-{seed}'/'sampled-row-placement').resolve()
    archive = paired_root/'comparison.json'
    published = paired_root/'paired-comparison.json'
    if not published.is_file() and not (publish and archive.is_file()):
        return None
    if not archive.is_file():
        raise ValueError('Published pair lacks a native comparison')
    manifest = sampled_replay(root.resolve(),seed,None,verify_only=True)
    placement = read(manifest)
    if manifest.parent != paired_root or placement['floorplan'] != handoff['floorplan'] or placement['point'] != handoff['point']:
        raise ValueError('Final pair belongs to a different floorplan')
    require_finished_branches(paired_root,placement)
    verified = run_stages(paired_root,'both','finish',None,True,1,sampled=placement)
    comparison = dict(point=handoff['point'],seed=seed,placement=ref(manifest),native=ref(archive),
                      metrics=verified['metrics'],researchMinusOfficial=verified['researchMinusOfficial'])
    if publish:
        publish_baseline_comparison(published,comparison)
    if read(published) != comparison:
        raise ValueError('Published sampled pair differs from native final reports')
    return dict(comparison=ref(published),researchMinusOfficial=comparison['researchMinusOfficial'])


def sampled_replay(root, seed, timeout, *, verify_only=False):
    import fcntl
    from m02_sampled_ibex_pairs import assigned_pairs, checked_shared_result, official_readback
    from m02_architecture_doe import pair_directory
    handoff,layout_file,assignments=assigned_pairs(root)
    sample,pair=next((row,config) for row,config in assignments if row['seed']==seed)
    directory=pair_directory(root,handoff)/f'seed-{seed}'
    layout=read(layout_file)
    synthesis=checked(layout['source'])
    settings,expected=paired_settings(read(checked(read(synthesis)['inputs'])),sample)
    if expected!=pair or read(directory/'research/pair-settings.json')!=dict(pair,resolved=settings):
        raise ValueError('Research placement differs from the assigned seed')
    if (directory/'official-reuse.json').is_file():
        result=checked_shared_result(directory,pair)
    else:
        matches=list(directory.glob('official-attempt-*/official-readback.json'))
        if len(matches)!=1:
            raise ValueError('Expected one verified official branch')
        result=matches[0].with_name('result.json')
        if read(matches[0])!=official_readback(result,pair):
            raise ValueError('Official placement differs from the assigned seed')
    request=read(checked(pair['reference']))
    variants=dict(official=Path(request['platform'])/request['designNickname']/'scan',
                  research=checked(layout['database']).parent.relative_to(synthesis.parent/'work/results'))
    sources=dict(research=directory/'research/work',official=result.parent/'work')
    hook=Path(__file__).resolve().with_name('m02_seed_detail_place.tcl')
    out=directory/'sampled-row-placement'
    if verify_only and not (out/'paired-placement.json').is_file():
        raise ValueError('Missing paired placement manifest')
    out.mkdir(exist_ok=True)
    with (out/'placement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        native,stage=placement_script(out,request['flowSource'])
        records={}
        for branch in ('official','research'):
            variant=variants[branch]
            source=sources[branch]
            checkpoints={name:ref(source/'results'/variant/name) for name in ('3_4_place_resized.odb','2_floorplan.sdc')}
            attempts=out/branch
            attempts.mkdir(exist_ok=True)
            completed=list(attempts.glob('attempt-*/placed.json'))
            if not completed:
                if verify_only:
                    raise ValueError('Missing archived placement for '+branch)
                from tempfile import mkdtemp
                attempt=Path(mkdtemp(prefix='attempt-',dir=attempts))
                if branch=='official':
                    variables=dict(request['makeVariables'])
                    locked=result.parent/'locked-bin'
                else:
                    variables=dict(v.split('=',1) for v in layout['command'] if '=' in v)
                    locked=synthesis.parent/'locked-bin'
                place_branch(branch,attempt,source,variant,variables,locked,request,settings,pair,hook,native,stage,timeout)
                completed=[attempt/'placed.json']
            receipt,=completed
            row=read(receipt)
            inputs=read(checked(row['inputs']))
            if (inputs['inputs']!=checkpoints or inputs['settings']!=pair or inputs['branch']!=branch
                    or inputs['nativeStage']!=ref(native) or inputs['placementStage']!=ref(stage)
                    or inputs['seedHook']!=ref(hook)):
                raise ValueError('Stored placement differs from sampled branch inputs')
            attempt=receipt.parent
            result_dir=attempt/'work/results'/variant
            expected_paths=dict(database=result_dir/'3_place.odb',constraints=result_dir/'3_place.sdc',
                                readback=attempt/'check.log',inputs=attempt/'inputs.json')
            if any(checked(row[field])!=path for field,path in expected_paths.items()):
                raise ValueError('Placement products refer to a different attempt')
            if any(ref(result_dir/name)['sha256']!=binding['sha256'] for name,binding in checkpoints.items()):
                raise ValueError('Copied placement checkpoint differs from the source')
            records[branch]=ref(receipt)
        manifest=out/'paired-placement.json'
        delivery=dict(point=handoff['point'],seed=seed,floorplan=ref(layout_file),official=ref(result),branches=records)
        if manifest.is_file():
            if read(manifest)!=delivery:
                raise ValueError('Stored paired placement differs from its verified branches')
        else:
            save(manifest,delivery)
        return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--point',choices=['h7-v095','h7-v105','h9-v095','h9-v105'],default='h7-v095')
    args = parser.parse_args()
    replay(args.release.resolve(),args.out.resolve(),args.point)
