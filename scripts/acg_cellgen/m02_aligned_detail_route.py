"""Continue the sampled Ibex router using the aligned global routing checkpoint."""
import argparse
import fcntl
import os
from pathlib import Path
import time

from m02_route_sampled_alignment import attempts, checked, read, ref, save
from m02_finish_replayed_pair import (routing_log_lines, routing_progress, run_stage,
    verify_cts_constraints, verify_guides, verify_route_antennas, verify_routed_database,
    verify_routing_handoff, validate_route_drc)


def handoff(work, variant, command, clock, db, guide_digest, *, restored=None):
    results = work/'results'/variant
    if checked(db) != results/'5_1_grt.odb' or clock != results/'4_cts.sdc':
        raise ValueError('Global route checkpoint belongs to another work directory')
    settings = dict(arg.split('=',1) for arg in command if '=' in arg)
    native = work/'logs'/variant/'5_1_grt.log'
    lines = routing_log_lines(native,routing_progress(native),int(settings['NUM_CORES']))
    verify_routing_handoff(lines,results,'grt',ref(Path(settings['LIB_FILES'])),database=restored)
    next_sdc = results/'5_1_grt.sdc'
    for line in ('write_db '+str(checked(db)), 'write_sdc -no_timestamp '+str(next_sdc)):
        if lines.count(line)!=1:
            raise ValueError('Missing native checkpoint output: '+line)
    verify_cts_constraints(clock,next_sdc)
    guide = results/'route.guide'
    if ref(guide)['sha256']!=guide_digest:
        raise ValueError('Routing guides differ from accepted global route')
    geometry = verify_guides(checked(db),guide,settings['OPENROAD_EXE'])
    return dict(database=db,ctsConstraints=ref(clock),constraints=ref(next_sdc),guide=ref(guide),
                guideReadback=geometry,nativeLog=ref(native))


def detail_outputs(work,variant,command,seed):
    args = dict(arg.split('=',1) for arg in command if '=' in arg)
    results = work/'results'/variant
    logs = work/'logs'/variant
    reports = work/'reports'/variant
    log = logs/'5_2_route.log'
    lines = routing_log_lines(log,routing_progress(log),int(args['NUM_CORES']))
    verify_routing_handoff(lines,results,'route',ref(Path(args['LIB_FILES'])))
    executed = [line.split() for line in lines if line.startswith('detailed_route ')]
    if not executed:
        raise ValueError('Missing native detailed route')
    for call in executed:
        for flag,expected in [('-or_seed',str(seed)),('-output_maze',str(results/'maze.log')),
                              ('-output_drc',str(reports/'5_route_drc.rpt'))]:
            if call.count(flag)!=1 or call[call.index(flag)+1:][:1]!=[expected]:
                raise ValueError('Unexpected detailed routing option: '+flag)
    db = results/'5_2_route.odb'
    metrics = logs/'5_2_route.json'
    validate_route_drc(read(metrics))
    if (reports/'5_route_drc.rpt').stat().st_size:
        raise ValueError('Detailed routing markers remain')
    return dict(database=ref(db),nativeLog=ref(log),metrics=ref(metrics),
                connectivity=verify_routed_database(db,args['OPENROAD_EXE']),
                antennas=verify_route_antennas(db,metrics,reports/'drt_antennas.log',args['OPENROAD_EXE']))


def run(comparison, attempt, timeout, wait, *, through="detail"):
    record = read(attempt/'inputs.json')
    if (record['comparison']!=ref(comparison) or record['branch']!='research'
            or attempt.parent!=comparison.parent/'research'):
        raise ValueError('Expected the research routing attempt for this comparison')
    deadline = time.monotonic()+wait
    while True:
        row, = [r for r in attempts(comparison,'research') if r['inputs']==ref(attempt/'inputs.json')]
        if row['state']=='global-route-verified':
            break
        if row['state'] not in ('routing','no-native-worker-observed') or time.monotonic()>=deadline:
            raise ValueError('Global route has no verified output: '+row['state'])
        time.sleep(min(20,max(0,deadline-time.monotonic())))
    work = attempt/'work'
    result = read(checked(row['result']))
    db = checked(result['database'])
    variant = db.parent.relative_to(work/'results')
    clock = db.with_name('4_cts.sdc')
    branch = read(comparison)['branches']['research']
    if (record['aligned'] != branch['alignedDatabase']
            or ref(db.with_name('4_cts.odb'))['sha256'] != ref(checked(record['aligned']))['sha256']):
        raise ValueError('Native global routing used a different aligned clock-tree database')
    if ref(clock)['sha256']!=ref(checked(record['constraints']))['sha256']:
        raise ValueError('Staged clock constraints differ from verified input')
    inputs = handoff(work,variant,record['command'],clock,result['database'],result['guides']['guideSha256'])
    base = record['command']
    if base[-1]!='do-grt' or not base[-2].startswith('PRE_GLOBAL_ROUTE_TCL='):
        raise ValueError('Unexpected sampled global route command')
    command = [*base[:-2],'do-5_2_route']
    request = dict(globalRoute=row['result'],inputs=inputs,command=command)
    with (attempt/'detail.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt = attempt/'detail-result.json'
        if receipt.exists() and read(receipt)['request']!=request:
            raise ValueError('Previously completed detailed routing used different inputs')
        if not receipt.exists():
            original=checked(read(comparison)['branches']['research']['cts']).parent
            log = next(attempt/f'detail-{i}.log' for i in range(1,10000) if not (attempt/f'detail-{i}.log').exists())
            run_stage(command,dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH']),log,timeout)
        proof=dict(request=request,output=detail_outputs(work,variant,command,read(comparison)['seed']))
        if receipt.exists() and read(receipt)!=proof:
            raise ValueError('Previously saved detailed routing outputs differ')
        if not receipt.exists():
            save(receipt,proof)
        print(receipt,flush=True)
    if through=='finish':
        from m02_aligned_finish import finish
        return finish(comparison,attempt,receipt,timeout)
    return receipt


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('comparison',type=Path)
    cli.add_argument('attempt',type=Path)
    cli.add_argument('--timeout',type=int,default=1800)
    cli.add_argument('--wait-seconds',type=int,default=0)
    cli.add_argument('--through',choices=('detail','finish'),default='finish')
    args=cli.parse_args()
    run(args.comparison.resolve(strict=True),args.attempt.resolve(strict=True),args.timeout,args.wait_seconds,through=args.through)
