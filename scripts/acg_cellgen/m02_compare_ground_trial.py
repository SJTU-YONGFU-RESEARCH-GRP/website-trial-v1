"""Compare target markers against independently reopened local routing reports."""
import argparse
from collections import Counter
import json
import re
from pathlib import Path

from m02_ibex_finish_from_floorplan import checked, ref


def markers(reference):
    lines = checked(reference).read_text().splitlines()
    if len(lines)%3:
        raise ValueError('Incomplete native marker')
    rows = []
    for i in range(0,len(lines),3):
        rule,sources,box = (row.strip() for row in lines[i:i+3])
        if not (rule.startswith('violation type: ') and sources.startswith('srcs: ') and box.startswith('bbox = ')):
            raise ValueError('Invalid native marker')
        rows.append((rule[16:],tuple(sorted(sources.split()[1:])),box))
    return rows


def read_case(row, input_database):
    inspection = row['inspection']
    if 'markers' in inspection:
        marker_ref, log_ref = inspection['markers'], inspection['log']
        database = checked(inspection['database'])
        expected = inspection['routingViolations']
    else:
        marker_ref, log_ref = row['reopened'], inspection
        database = checked(row['database'])
        expected = row['violations']
    if not database.resolve().is_relative_to(input_database.parent.resolve()):
        raise ValueError('Routed database belongs to another trial input')
    if any(Path(item['path']).parent != database.parent for item in (marker_ref, log_ref, row['native'])):
        raise ValueError('Route reports and database belong to different runs')
    connectivity = re.findall(r'^M02_FINAL_CONNECTIVITY ([01]) ([0-9]+)$', checked(log_ref).read_text(), re.M)
    if len(connectivity) != 1:
        raise ValueError('Missing or ambiguous independent connectivity result')
    routed, wires = connectivity[0]
    reopened = Counter(markers(marker_ref))
    if sum(reopened.values()) != expected:
        raise ValueError('Inconsistent independent count')
    return reopened, routed == '1', int(wires)


def compare(path):
    trial = json.loads(path.read_text())
    extraction = json.loads(checked(trial['extraction']).read_text())
    source = json.loads(checked(extraction['source']).read_text())
    archive = markers(source['report'])
    targets = {}
    for group in extraction['targetMarkers']:
        for hit in group['connectedPinHits']:
            number = hit['marker']
            if not 1 <= number <= len(archive):
                raise ValueError('Marker index outside native report')
            item = archive[number-1]
            if (item[0]!=hit['rule'] or set(item[1])!={'net:'+group['net'],'net:'+group['rail']}
                    or not item[2].endswith(' on Layer '+group['layer'])):
                raise ValueError('Target marker differs from its source')
            targets[number]=item
    result = {}
    inventories = {}
    for case in ('baseline','candidate'):
        row = trial['cases'][case]
        reopened, routed, wires = read_case(row, checked(extraction[case]))
        inventories[case]=reopened
        result[case]=dict(wiredSignals=wires,routed=routed,
                          violations=sum(reopened.values()),nativeAgrees=reopened==Counter(markers(row['native'])),
                          targetMarkerNumbers=[number for number,item in targets.items() if reopened[item]],
                          groundMarkers=sum(n for item,n in reopened.items() if 'net:VSS' in item[1]))
    baseline, candidate = inventories['baseline'], inventories['candidate']
    added = sum((candidate-baseline).values())
    targets_fixed = bool(targets) and all(baseline[item] and not candidate[item] for item in targets.values())
    comparable = all(case['nativeAgrees'] and case['routed'] and case['wiredSignals']==len(extraction['terminals'])
                     for case in result.values())
    return dict(localTargetFixVerified=comparable and targets_fixed and added==0,
                addedMarkers=added,removedMarkers=sum((baseline-candidate).values()),trial=ref(path),sourceReport=source['report'],targetMarkerNumbers=sorted(targets),cases=result,
                sharedMarkers=sum((inventories['baseline'] & inventories['candidate']).values()))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trial',type=Path)
    parser.add_argument('--require-local-fix',action='store_true',
                        help='Return failure unless all target markers disappear with full local routing and no new markers')
    args = parser.parse_args()
    result = compare(args.trial)
    print(json.dumps(result,indent=2))
    if args.require_local_fix and not result['localTargetFixVerified']:
        raise SystemExit(3)
