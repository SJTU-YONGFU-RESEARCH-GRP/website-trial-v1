"""Compare original and proposed placements on an extracted seed-1 Ibex routing case."""
import argparse
import os
from pathlib import Path
import subprocess

from m02_sampled_routing_recovery import checked, inspect_snapshot_final_route, read, ref, save


def replay(capture, placed, executable, output):
    record = read(capture)
    previous = record['finalRouteInspection']
    report = read(checked(record['receiverClearance']['report']))
    trial = report['placementTrial']
    if (report['database'] != previous['database'] or report['markers'] != previous['markers']
            or not trial['moves'] or not trial['candidatePlacement']['legal']):
        raise ValueError('Expected verified placement candidates for this inspected route')
    checked(previous['database'])
    original_markers = checked(previous['markers']).read_bytes()
    output.mkdir(parents=True, exist_ok=False)
    driver = Path(__file__).with_suffix('.tcl')
    results = {}
    for name in ('original','candidate'):
        work = output/name
        work.mkdir()
        # Pass names as data through environment entries, including escaped RTL names.
        env = dict(os.environ,M02_TRIAL_DB=str(placed),M02_TRIAL_COUNT=str(len(trial['moves'])),
                   M02_TRIAL_MOVE=str(int(name=='candidate')))
        for i,move in enumerate(trial['moves']):
            for field,value in zip(('NAME','MASTER','X','Y','DX'),(move['instance'],move['master'],*move['fromDbu'],move['dx'])):
                env[f'M02_TRIAL_{field}_{i}']=str(value)
        log = work/'route.log'
        with log.open('w') as stream:
            subprocess.run([executable,'-no_init','-threads','1','-exit',driver],cwd=work,env=env,
                           stdout=stream,stderr=subprocess.STDOUT,timeout=120,check=True)
        row = inspect_snapshot_final_route(work/'routed.odb',executable,work,60)
        markers = checked(row['markers']).read_bytes()
        if (not row['designIsRouted'] or row['wiredSignals']!=previous['wiredSignals']
                or markers!=(work/'native.drc').read_bytes()):
            raise ValueError('Independent route inspection differs from native result')
        if name=='original' and markers!=original_markers:
            raise ValueError('Original placement did not reproduce the inspected markers')
        results[name]=dict(inspection=row,runLog=ref(log))
    receipt=dict(scope='extracted-seed-1-ibex-route',capture=ref(capture),placementSource=ref(placed),
                 driver=ref(driver),moves=trial['moves'],results=results)
    comparison = output/'comparison.json'
    save(comparison,receipt)
    return comparison


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('capture','placed','openroad','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    print(replay(*(p.resolve() for p in (args.capture,args.placed,args.openroad,args.output))))
