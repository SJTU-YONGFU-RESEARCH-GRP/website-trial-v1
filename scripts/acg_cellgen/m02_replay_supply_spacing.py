"""Route one guided net with its power grid and neighboring cells, then reopen the result."""
import argparse
import os
import subprocess
from pathlib import Path
from m02_sampled_routing_recovery import checked, inspect_snapshot_final_route, read, ref, save


def marker_keys(path):
    lines = path.read_text().splitlines()
    if len(lines) % 3:
        raise ValueError('Incomplete native marker report')
    return [(lines[i].strip(), tuple(sorted(lines[i+1].split()[1:])), lines[i+2].strip())
            for i in range(0, len(lines), 3)]


def replay(connections, geometry, output, iterations=4, guided_neighbors=False):
    source, rails = read(connections), read(geometry)
    net = source['pinOverlap']['net']
    if (rails['database'] != source['globalDatabase'] or rails['report'] != source['report']
            or rails['net'] != net or not net.startswith('net:') or not rails['markers']):
        raise ValueError('Supply geometry differs from selected routing markers')
    original = marker_keys(checked(rails['report']))
    database = checked(rails['database'])
    plan = read(checked(source['plan']))
    if (plan['point'],plan['seed']) != (source['point'],source['seed']):
        raise ValueError('Route plan differs from selected experiment')
    exe, = plan['branches'][source['side']]['effective']['OPENROAD_EXE']
    boxes = [row['bounds'] for row in rails['markers']]
    bounds = [op(b[i] for b in boxes) for i,op in enumerate((min,min,max,max))]
    env = dict(os.environ,M02_SOURCE_DB=str(database),M02_NET=net[4:],M02_SEED=str(plan['seed']),
               M02_KEEP_GUIDED_NEIGHBORS=str(int(guided_neighbors)),
               M02_MARKER_LAYERS=" ".join(sorted({row["layer"] for row in rails["markers"]})),
               M02_ITERATIONS=str(iterations),M02_MARKER_BOUNDS=' '.join(map(str,bounds)))
    script = Path(__file__).with_name('m02_extract_supply_spacing.tcl')
    output.mkdir(parents=True, exist_ok=False)
    log = output/'route.log'
    with log.open('w') as stream:
        subprocess.run([exe,'-no_init','-threads','1','-exit',str(script)],cwd=output,env=env,
                       stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=180)
    rows = log.read_text().splitlines()
    counts, = [line.split()[1:] for line in rows if line.startswith('M02_EXTRACT ')]
    cells, terminals, guides = map(int,counts)
    expected = sum(pin['count'] for pins in source['sources'][net]['connectedCellPins'].values() for pin in pins.values())
    if terminals != expected or guides<=0:
        raise ValueError('Local net connectivity differs from global readback')
    final = inspect_snapshot_final_route(output/'routed.odb',exe,output,120)
    signals = {}
    for line in rows:
        if line.startswith('M02_SIGNAL '):
            _, name, instances, ports, guide_count = line.split()
            signals[name] = dict(instancePins=int(instances),ports=int(ports),guides=int(guide_count))
    if net[4:] not in signals or not final['designIsRouted'] or final['wiredSignals']!=len(signals):
        raise ValueError('Retained signal inventory differs from routed connectivity')
    native = marker_keys(output/'route.drc')
    reopened = marker_keys(checked(final['markers']))
    from collections import Counter
    if Counter(native) != Counter(reopened):
        raise ValueError('Native and reopened markers differ')
    remaining = Counter(reopened)
    reproduced = []
    for row in rails['markers']:
        key = original[row['marker']-1]
        if remaining[key]:
            reproduced.append(row['marker'])
            remaining[key] -= 1
    save(output/'verification.json',dict(connections=ref(connections),geometry=ref(geometry),script=ref(script),
         routeLog=ref(log),nativeMarkers=ref(output/'route.drc'),retainedInstances=cells,terminals=terminals,
         guidedNeighbors=guided_neighbors,retainedSignals=signals,iterationLimit=iterations,originalMarkerCount=len(rails['markers']),exactOriginalMarkers=reproduced,
         guides=guides,marginMicrons=10,inspection=final))
    return final


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for field in ('connections','geometry','output'):
        parser.add_argument(field,type=Path)
    parser.add_argument('--iterations', type=int, choices=range(1,65), default=4)
    parser.add_argument('--guided-neighbors', action='store_true',
                        help='Retain all signals whose same-layer guides overlap the marker envelope')
    args=parser.parse_args()
    print(replay(args.connections.resolve(),args.geometry.resolve(),args.output.resolve(),args.iterations,args.guided_neighbors))
