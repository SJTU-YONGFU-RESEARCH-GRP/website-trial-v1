"""Independently check every routed signal shape against the sampled cell boundary."""
from collections import Counter, defaultdict
from pathlib import Path
from m02_7t_latch_assembly_v1 import ref, put
import json


def disconnected_signals(data, nets):
    by_net = defaultdict(list)
    for item in data['regularWires']:
        by_net[item['net']].append((item, None))
    for pin in data['masterItems'] + data['btermItems']:
        if pin.get('terminalNet') in nets:
            label = '/'.join(filter(None, (pin.get('instance'), pin['terminal'])))
            by_net[pin['terminalNet']].append((pin, label))

    failures = {}
    for net in sorted(nets):
        entries = by_net[net]
        parents = list(range(len(entries)))
        def root(i):
            while parents[i] != i:
                parents[i] = parents[parents[i]]
                i = parents[i]
            return i

        layers, groups = defaultdict(list), {}
        for i, (item, pin) in enumerate(entries):
            key = ('pin', pin) if pin is not None else ('via', item.get('viaGroup'))
            if key[1] is not None:
                parents[root(i)] = root(groups.setdefault(key, i))
            layer = item['layer']
            if not (layer.startswith('met') or layer == 'li1'):
                continue
            left, bottom, right, top = item['box']
            for j in layers[layer]:
                l, b, r, t = entries[j][0]['box']
                dx, dy = min(right, r)-max(left, l), min(top, t)-max(bottom, b)
                if min(dx, dy) >= 0 and max(dx, dy) > 0:
                    parents[root(i)] = root(j)
            layers[layer].append(i)
        components = defaultdict(set)
        for i, (_, pin) in enumerate(entries):
            pins = components[root(i)]
            if pin is not None:
                pins.add(pin)
        if len(components) != 1 or not any(components.values()):
            failures[net] = [sorted(pins) for pins in components.values()]
    return failures


def inspect(work):
    import odb
    from paired_physical_flow_v1 import _collect_final
    plan=json.loads((work/'plan.json').read_text())
    db=odb.dbDatabase.create()
    odb.read_db(db,str(work/'routed.odb'))
    block=db.getChip().getBlock()
    if block.getDbUnitsPerMicron()!=1000 or block.getName()!=plan['cell']:
        raise ValueError('Unexpected routed database units or design')
    nets={n.getName() for n in block.getNets() if n.getWire() is not None}
    if nets!=set(plan['nets'])-{'VDD','VSS'}:
        raise ValueError('Routed signals differ from the cell plan')
    data=_collect_final(block,odb,signal_owners=True)
    shapes=data['regularWires']
    left,bottom,right,top=plan['parentBoundsNm']
    outside=[]
    for item in shapes:
        x1,y1,x2,y2=item['box']
        if x1<left or y1<bottom or x2>right or y2>top:
            outside.append(item)
    result=dict(plan=ref(work/'plan.json'),database=ref(work/'routed.odb'),signals=sorted(nets),
                shapeCounts=dict(Counter(item['layer'] for item in shapes)),outside=outside,
                parentBoundsNm=plan['parentBoundsNm'])
    result['disconnectedSignals']=disconnected_signals(data,nets)
    put(work/'wire-bounds.json',result)
    return result


def verify(work,router,run):
    module=Path(__file__).resolve()
    script=work/'check-wire-bounds.py'
    script.write_text(f'import sys\nfrom pathlib import Path\nsys.path.insert(0,{str(module.parent)!r})\n'
                      f'from {module.stem} import inspect\ninspect(Path({str(work)!r}))\n')
    run(work,'check-wire-bounds',[str(router),'-python','-exit',str(script)],60)
    return json.loads((work/'wire-bounds.json').read_text())
