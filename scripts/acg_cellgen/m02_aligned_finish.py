"""Produce final GDS and same-seed metrics from a verified aligned Ibex detailed route."""
import fcntl
import os
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_finish_replayed_pair import (STAGES, branch_seed_evidence, checked, finish_library_inputs,
    research_stream_options, run_stage, save, verify_final_supplies)
from m02_sampled_routing_recovery import finish_outputs


def measure_finish(original, work, variant, command, detail, seed):
    results = work/'results'/variant
    if checked(detail['database']) != results/'5_2_route.odb':
        raise ValueError('Detailed route belongs to another work directory')
    if checked(detail['metrics']) != work/'logs'/variant/'5_2_route.json':
        raise ValueError('Detailed routing metrics belong to another attempt')
    placed = read(checked(read(original/'placed.json')['inputs']))
    if placed['settings']['seed'] != seed:
        raise ValueError('Selected seed differs from the placement settings')
    # Bind selected library files to the original detailed placement, then resolve them again at finish.
    original_args = dict(arg.split('=',1) for arg in placed['command'] if '=' in arg)
    views = {name:ref(Path(original_args[key])) for name,key in
             [('liberty','LIB_FILES'),('lef','SC_LEF'),('commonGds','GDS_FILES')]}
    used = finish_library_inputs(command,views,work,variant.name)
    args = dict(arg.split('=',1) for arg in command if '=' in arg)
    if Path(args['WORK_HOME'])!=work or ref(Path(args['OPENROAD_EXE']))!=ref(Path(original_args['OPENROAD_EXE'])):
        raise ValueError('Final executable or work directory differs from native placement')
    seeds = branch_seed_evidence(original,work,variant)
    if seeds['seed']!=seed:
        raise ValueError('Final implementation seed differs from the selected pair')
    proof = finish_outputs(work,variant,args['OPENROAD_EXE'],args['KLAYOUT_EXE'])
    if proof['native']['nativeArtifacts'][str((results/'5_2_route.odb').relative_to(work))]['sha256']!=detail['database']['sha256']:
        raise ValueError('Final report uses a different routed database')
    return dict(**proof,libraryInputs=used,seeds=seeds,
                supplies=verify_final_supplies(results/'6_final.odb',args['OPENROAD_EXE']))


def finish(comparison, attempt, detail_receipt, timeout):
    detail = read(detail_receipt)
    routing = read(attempt/'inputs.json')
    if (detail_receipt != attempt/'detail-result.json' or checked(routing['comparison'])!=comparison
            or routing['branch']!='research' or attempt.parent!=comparison.parent/'research'
            or checked(detail['request']['globalRoute'])!=attempt/'result.json'):
        raise ValueError('Final stream requires the detailed route of this aligned research branch')
    snapshot = read(comparison)
    original = checked(snapshot['branches']['research']['cts']).parent
    work = attempt/'work'
    db = checked(detail['output']['database'])
    variant = db.parent.relative_to(work/'results')
    if detail['request']['command'] != [*routing['command'][:-2],'do-5_2_route']:
        raise ValueError('Detailed route used a different command')
    base = detail['request']['command'][:-1]
    env = dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH'])
    with (attempt/'finish.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        native = attempt/'finish-native.json'
        receipt = attempt/'finish-result.json'
        previous = read(native) if native.exists() else None
        options = research_stream_options(base,attempt,previous['command'] if previous else None)
        command = [*base,*options,*STAGES[-1][1]]
        if not previous:
            log = next(attempt/f'finish-{i}.log' for i in range(1,10000) if not (attempt/f'finish-{i}.log').exists())
            run_stage(command,env,log,timeout)
        else:
            log = checked(previous['log'])
        record = dict(command=command,log=ref(log),detail=ref(detail_receipt),
                      database=ref(db.with_name('6_final.odb')),gds=ref(db.with_name('6_final.gds')))
        if previous and record!=previous:
            raise ValueError('Native finish differs from saved input or final stream')
        if not previous:
            save(native,record)
        proof = measure_finish(original,work,variant,command,detail['output'],snapshot['seed'])
        result = dict(comparison=ref(comparison),branch='research',nativeStage=ref(native),outputs=proof)
        if receipt.exists() and read(receipt)!=result:
            raise ValueError('Final report differs from accepted finish')
        if not receipt.exists():
            save(receipt,result)
        from m02_route_sampled_alignment import attempts
        official = [row for row in attempts(comparison,'official') if row['state']=='reused-identical-finish']
        if official:
            from m02_sampled_alignment import replay_pair_inputs
            replay_pair_inputs(comparison,comparison.parent.parent/'paired-placement.json')
            reference, = official
            official_metrics = reference['metrics']
            research_metrics = proof['metrics']
            if set(research_metrics)!=set(official_metrics):
                raise ValueError('Final reports contain different metric sets')
            delta = {key:research_metrics[key]-official_metrics[key] for key in research_metrics}
            paired = dict(point=snapshot['point'],seed=snapshot['seed'],alignment=ref(comparison),
                          research=ref(receipt),official=reference['result'],
                          layouts=dict(research=proof['gds'],official=reference['gds']),
                          metrics=dict(research=research_metrics,official=official_metrics),researchMinusOfficial=delta)
            pair_receipt = attempt/'paired-finish.json'
            if pair_receipt.exists() and read(pair_receipt)!=paired:
                raise ValueError('Previously recorded paired finish differs from the verified branches')
            if not pair_receipt.exists():
                save(pair_receipt,paired)
        print(receipt,flush=True)
        return receipt


def collected_aligned_pair(root, handoff, seed, paired_root):
    """Read back a completed routed pair without starting any missing implementation stage."""
    entries = list(paired_root.glob('paired-alignment-*/research/global-route-*/paired-finish.json'))
    if not entries:
        return None
    if len(entries) != 1:
        raise ValueError('Multiple aligned finishes for the same sample and seed')
    from m02_replay_paired_detail_place import sampled_replay
    from m02_aligned_detail_route import run
    publication, = entries
    attempt = publication.parent
    comparison = attempt.parent.parent/'comparison.json'
    manifest = sampled_replay(root.resolve(),seed,None,verify_only=True)
    placement = read(manifest)
    if (manifest != paired_root/'paired-placement.json' or placement['point'] != handoff['point']
            or placement['floorplan'] != handoff['floorplan'] or placement['seed'] != seed
            or read(comparison)['placement'] != ref(manifest)):
        raise ValueError('Aligned finish belongs to another sampled floorplan')
    required = ('inputs.json','result.json','detail-result.json','finish-native.json','finish-result.json')
    if not all((attempt/name).is_file() for name in required):
        raise ValueError('Published aligned pair lacks a native stage receipt')
    if not (comparison.parent/'official'/'identical-finish.json').is_file():
        raise ValueError('Published aligned pair lacks its official final result')
    run(comparison,attempt,1,0,through='finish')
    pair = read(publication)
    return dict(comparison=ref(publication),researchMinusOfficial=pair['researchMinusOfficial'])
