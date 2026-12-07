"""Trace the most frequently marked routing sources to their global-checkpoint connections."""
import argparse
import json
import subprocess
import re
from collections import Counter
from contextlib import closing
from tempfile import TemporaryDirectory
from pathlib import Path

from m02_ibex_finish_from_floorplan import checked, ref
from m02_sampled_routing_recovery import (checked_staged_input, detail_entry, detail_marker_summary, normal_access_inputs,
                                          read, runtime_environment, verify_first_pass_snapshot)


def pin_overlaps(report, source, shape_file, access_file=None):
    from decimal import Decimal
    from math import ceil, floor
    import sqlite3

    # Coordinates in the marker file are microns. Preserve the original report row number.
    lines = checked(report).read_text().splitlines()
    markers = {}
    shorts = []
    with shape_file.open() as shapes, closing(sqlite3.connect(':memory:')) as db:
        units = int(next(shapes))
        db.execute('CREATE VIRTUAL TABLE bounds USING rtree_i32(id,xmin,xmax,ymin,ymax)')
        for i in range(0,len(lines),3):
            sources = lines[i+1].split()[1:]
            if source not in sources:
                continue
            match = re.fullmatch(r'\s*bbox = \(([^,]+), ([^)]+)\) - \(([^,]+), ([^)]+)\) on Layer (\S+)',lines[i+2])
            if not match:
                raise ValueError('Invalid native marker coordinates')
            left,bottom,right,top = [Decimal(x)*units for x in match.groups()[:4]]
            index = i//3+1
            markers[index] = dict(rule=lines[i].split(': ',1)[1],layer=match[5],pins=set())
            if markers[index]['rule']=='Short':
                shorts.append(dict(marker=index,layer=match[5],sources=sources,
                                   boundsMicrons=list(match.groups()[:4])))
            # Expand the index rectangle and apply exact bounds in the subsequent comparison.
            db.execute('INSERT INTO bounds VALUES(?,?,?,?,?)',(index,floor(left),ceil(right),floor(bottom),ceil(top)))
            markers[index]['bounds'] = (left,bottom,right,top)
        if not markers:
            raise ValueError('Selected net has no markers in this interval report')
        for row in shapes:
            layer,x1,y1,x2,y2,master,pin,instance = row.rstrip('\n').split('\t')
            x1,y1,x2,y2 = map(int,(x1,y1,x2,y2))
            for (index,) in db.execute('SELECT id FROM bounds WHERE xmax>=? AND xmin<=? AND ymax>=? AND ymin<=?',(x1,x2,y1,y2)):
                marker = markers[index]
                l,b,r,t = marker['bounds']
                if marker['layer']==layer and x1<=r and x2>=l and y1<=t and y2>=b:
                    marker['pins'].add((master,pin,instance))
        if access_file is not None:
            access = {}
            with access_file.open() as stream:
                for line in stream:
                    fields = line.rstrip('\n').split('\t')
                    if fields[0]=='TERM':
                        _,master,pin,instance,n = fields
                        group = access.setdefault(master,{}).setdefault(pin,dict(terminals=0,withoutPreferredPoint=0,layers={}))
                        group['terminals'] += 1
                        if int(n)==0:
                            group['withoutPreferredPoint'] += 1
                    else:
                        tag,layer,x,y = fields
                        if tag!='AP':
                            raise ValueError('Invalid preferred access point record')
                        x,y = int(x),int(y)
                        group['layers'][layer] = group['layers'].get(layer,0)+1
                        for (index,) in db.execute('SELECT id FROM bounds WHERE xmin<=? AND xmax>=? AND ymin<=? AND ymax>=?',(x,x,y,y)):
                            marker = markers[index]
                            l,b,r,t = marker['bounds']
                            if marker['layer']==layer and l<=x<=r and b<=y<=t:
                                marker.setdefault('preferredPoints',[]).append(dict(master=master,pin=pin,instance=instance,
                                                                                   xDbu=x,yDbu=y))
    hits = [dict(marker=index,rule=m['rule'],layer=m['layer'],
                 connectedPins=[dict(master=k,pin=p,instance=i) for k,p,i in sorted(m['pins'])])
            for index,m in markers.items() if m['pins']]
    result = dict(net=source,markers=len(markers),overlappingMarkers=len(hits),hits=hits,shortMarkers=shorts)
    if access_file is not None:
        point_hits = [dict(marker=i,layer=m['layer'],points=m['preferredPoints'])
                      for i,m in markers.items() if m.get('preferredPoints')]
        result['preferredAccess'] = dict(databaseUnitsPerMicron=units,byCellPin=access,
                                         overlappingMarkers=len(point_hits),hits=point_hits)
    return result


def compare_intervals(previous, current):
    """Match recorded markers, bounding recurrence when the previous inventory is partial."""
    def identities(summary):
        lines = checked(summary['report']).read_text().splitlines()
        if len(lines) != 3 * summary['listedMarkers']:
            raise ValueError('Marker comparison requires complete interval reports')
        return [(lines[i].split(': ',1)[1], tuple(sorted(lines[i+1].split()[1:])),
                        lines[i+2].strip()) for i in range(0,len(lines),3)]
    if not current['complete']:
        raise ValueError('Marker comparison requires a complete interval for the current iteration')
    rows = identities(current)
    old, new = Counter(identities(previous)), Counter(rows)
    common = old & new
    rules, sources = Counter(), Counter()
    for (rule, nets, bounds), count in common.items():
        rules[rule+' / '+bounds.rsplit(' on Layer ',1)[1]] += count
        for net in set(nets):
            sources[net] += count
    # Preserve row numbers in the current native report, including duplicate markers.
    remaining = common.copy()
    rail_pairs = {}
    for number, identity in enumerate(rows,1):
        if remaining[identity] == 0:
            continue
        remaining[identity] -= 1
        rule,nets,bounds = identity
        rails = set(nets) & {'net:VDD','net:VSS'}
        signals = set(nets) - rails
        if rule == 'Metal Spacing' and len(rails) == len(signals) == 1:
            signal, = signals
            rail, = rails
            if signal.startswith('net:'):
                key = (bounds.rsplit(' on Layer ',1)[1],rail[4:],signal[4:])
                rail_pairs.setdefault(key,[]).append(number)
    ranked = sorted(rail_pairs.items(),key=lambda item:(-len(item[1]),item[0]))
    supply_spacing = dict(observedMarkers=sum(map(len,rail_pairs.values())), mostFrequent=[
        dict(layer=layer,rail=rail,net=signal,markers=len(numbers),markerNumbers=numbers)
        for (layer,rail,signal),numbers in ranked[:10]])
    if not previous['complete']:
        missing = previous['violations'] - previous['listedMarkers']
        lower = sum(common.values())
        return dict(previousIteration=previous['iteration'], previousReport=previous['report'],
                    recurringSupplySpacing=supply_spacing,
                    previousListed=previous['listedMarkers'], previousUnlisted=missing,
                    recurringMin=lower, recurringMax=min(current['violations'], lower + missing),
                    observedRecurringByRuleAndLayer=dict(rules),
                    frequentObservedRecurringSources=dict(sorted(sources.items(),key=lambda pair:(-pair[1],pair[0]))[:10]))
    return dict(previousIteration=previous['iteration'], previousReport=previous['report'],
                    recurringSupplySpacing=supply_spacing,
                recurring=sum(common.values()), previousOnly=sum((old-new).values()),
                currentOnly=sum((new-old).values()), recurringByRuleAndLayer=dict(rules),
                frequentRecurringSources=dict(sorted(sources.items(),key=lambda pair:(-pair[1],pair[0]))[:10]))


def connections(attempt, pin_net=None):
    attempt = attempt.resolve(strict=True)
    side = attempt.parent.name
    receipt = read(attempt.parent/'global-route.json')
    plan_file = checked(receipt['plan'])
    if receipt['side'] != side or plan_file != attempt.parents[1]/'prepared.json':
        raise ValueError('Global route belongs to a different branch')
    plan = read(plan_file)
    config = plan['branches'][side]
    variant = Path(config['effective']['RESULTS_DIR'][0]).relative_to(attempt.parent/'work/results')
    results = attempt/'work/results'/variant
    database = results/'5_1_grt.odb'
    original, hooks = normal_access_inputs(attempt, attempt.parent/'global-route.json', variant, plan_file)
    staged = checked_staged_input(database, original, 'Detailed-route input differs from its assigned checkpoint')
    lines = (attempt/'run.log').read_text(errors='replace').splitlines()
    detail_entry(lines, results, plan['seed'], config.get('minAccessPoints'))
    markers = detail_marker_summary(lines, attempt, variant)
    if markers is None:
        raise ValueError('No complete interval marker report from this detailed-route pass')
    sources = {name:dict(markers=count,found=False) for name,count in markers['frequentSources'].items()}
    previous = detail_marker_summary(lines, attempt, variant, before_iteration=markers['iteration'])
    if previous is None:
        previous = detail_marker_summary(lines, attempt, variant, allow_partial=True,
                                         before_iteration=markers['iteration'])
    comparison = compare_intervals(previous, markers) if previous else None
    candidates = []
    if pin_net is True:
        candidates = comparison['recurringSupplySpacing']['mostFrequent'] if comparison else []
        if not candidates:
            raise ValueError('No recurring signal-to-supply spacing marker in the available intervals')
    nets = list(dict.fromkeys(c['net'] for c in candidates)) if candidates else ([pin_net] if pin_net else [])
    if comparison:
        repeated = comparison.get('frequentRecurringSources', comparison.get('frequentObservedRecurringSources', {}))
        for name, count in repeated.items():
            sources.setdefault(name, dict(found=False))['observedRecurringMarkers'] = count
    script = Path(__file__).with_suffix('.tcl')
    executable, = config['effective']['OPENROAD_EXE']
    inspection = staged
    snapshot = results/'snapshots/pass-1/pin_access.odb'
    if (pin_net and hooks and original == receipt['database'] and snapshot.is_file()
            and 'M02_PIN_ACCESS_CHECKPOINT '+str(snapshot) in lines):
        verification = verify_first_pass_snapshot(database, snapshot, executable)
        inspection = verification['snapshot']['database']
        database = checked(inspection)
    env = dict(runtime_environment(plan), M02_MARKER_DATABASE=str(database), M02_MARKER_SOURCES='\n'.join(sources),
               M02_PIN_SHAPES='',M02_PIN_NET='')
    with TemporaryDirectory(prefix='m02-marker-pins-') as tmp:
        requested = ['net:'+net for net in nets]
        for source in requested:
            sources.setdefault(source,dict(found=False))
        env.update(M02_MARKER_SOURCES='\n'.join(sources),M02_PIN_NET='\n'.join(requested),
                   M02_PIN_SHAPES=str(Path(tmp)/'shapes'))
        output = subprocess.check_output([executable,'-no_init','-no_splash','-exit','-threads','1',str(script)],
                                         env=env, text=True, timeout=180)
        overlaps = {}
        for index,source in enumerate(requested):
            shapes = Path(tmp)/f'shapes-{index}'
            if shapes.is_file():
                overlaps[source[4:]] = pin_overlaps(markers['report'],source,shapes,shapes.with_suffix('.access'))
    for line in output.splitlines():
        fields = line.split('\t')
        if fields[0] == 'M02_FOUND':
            sources[fields[1]]['found'] = True
        elif fields[0] == 'M02_INST':
            sources[fields[1]]['master'] = fields[2]
        elif fields[0] == 'M02_TERM':
            _,source,master,pin,count,instance = fields
            pins = sources[source].setdefault('connectedCellPins',{}).setdefault(master,{})
            pins[pin] = dict(count=int(count),exampleInstance=instance)
    result = dict(point=plan['point'],seed=plan['seed'],side=side,iteration=markers['iteration'],
                  listedMarkers=markers['listedMarkers'],report=markers['report'],globalDatabase=receipt['database'],
                  plan=receipt['plan'],sources=sources,inspectedDatabase=inspection)
    if comparison:
        result['intervalComparison' if previous['complete'] else 'partialIntervalComparison'] = comparison
    for net,overlap in overlaps.items():
        sources['net:'+net]['markers'] = overlap['markers']
    if candidates:
        inspected = []
        for candidate in candidates:
            numbers = set(candidate['markerNumbers'])
            overlap = overlaps.get(candidate['net'])
            inspected.append(dict(candidate,found=overlap is not None,connectedPinHits=[
                hit for hit in overlap['hits'] if hit['marker'] in numbers] if overlap else []))
        result['recurringSpacingCandidates'] = inspected
        available = [item for item in inspected if item['found']]
        if available:
            selected = max(available,key=lambda item:len(item['connectedPinHits']))
            result['selectedRecurringSpacing'] = selected
            result['pinOverlap'] = overlaps[selected['net']]
    elif pin_net:
        if pin_net not in overlaps:
            raise ValueError('Selected net is absent from the global database')
        result['pinOverlap'] = overlaps[pin_net]
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('detail_attempt',type=Path)
    parser.add_argument('--marker-net',nargs='?',const=True,help='Check marker overlap with same-layer cell pins on this net, or inspect recurring signal-to-supply spacing pairs')
    args = parser.parse_args()
    print(json.dumps(connections(args.detail_attempt,args.marker_net),indent=2))
