"""Compare one measured DFF event across four web-selected libraries."""
import argparse
from pathlib import Path

from dff_producer import require, ref
from m02_7t_dff_catalog import read
from m02_dff_event_windows import archive_windows
from m02_dff_pex_event import read_sources
from m02_ibex_finish_from_floorplan import checked, save
from m02_plan_dff_measurements import build, compatible
from m02_verify_dff_pex_events import publication_report

METRICS = ('railEventEnergyJ', 'deembeddedEnergyJ', 'effectiveCapacitanceF')


def models(request):
    entry = checked(request['modelEntry'])
    leaves = {checked(r): r['sha256'] for r in request['models'] if r != request['modelEntry']}
    lines = entry.read_text().splitlines()
    for path, digest in leaves.items():
        include = f'.include "{path}"'
        require(lines.count(include) == 1, 'unbound model include')
        lines[lines.index(include)] = f'.include {path.name} {digest}'
    require(len(leaves) == sum(line.lower().startswith('.include') for line in lines), 'extra model include')
    ordinary = checked(request['sourceProvenance']['thresholdVariant']['selectedOrdinaryNfet'])
    require(ordinary in leaves, 'threshold model absent from wrapper')
    return lines, ordinary.name, leaves[ordinary]


def point(release, coverage, event):
    web = build(release, [])
    campaign = read(coverage)
    if 'results' in campaign:
        publication=campaign['publication']
        source=checked(publication).parent/'request.json'
        circuit=campaign['extractedNetlist']
        archive_keys=['master','condition','gds','platformLiberty','extractedNetlist','publication']
        require(('geometryEquivalence' in campaign)==('storedGds' in campaign),'incomplete saved geometry identity')
        if 'storedGds' in campaign:
            archive_keys.extend(['storedGds','geometryEquivalence'])
        matches=[r for r in campaign['results'].values() if r['event']==event]
        require(len(matches)==1, f"{web['coordinate']} lacks a unique {event}")
        row=matches[0]
    else:
        inputs=campaign['inputs']
        publication=inputs['publication']
        source=checked(inputs['request'])
        circuit=inputs['modelNetlist']
        require(event in campaign['measured'], f"{web['coordinate']} lacks {event}")
        row=campaign['measured'][event]
    request=read(source)
    selected=web['cells'][request['master']]
    compatible(request,read(checked(selected['template'])))
    require(checked(publication)==source.parent/'published-check.json' and circuit==request['extractedNetlist'],
            'different published circuit')
    verified=publication_report(source.parent)
    if 'results' in campaign:
        require(all(campaign[k]==verified[k] for k in archive_keys),'normal event publication differs')
    else:
        require(publication==verified['publication'] and inputs['storedGds']==verified['storedGds'] and
                inputs['geometry']==verified['geometryEquivalence'],'unverified published geometry')
    receipt=checked(row['receipt'])
    pair=read(receipt)
    if 'results' in campaign:
        inputs=pair['inputs']
        require(inputs['request']==ref(source) and
                campaign['results'].get(str(inputs['index']))==row,'wrong normal event inputs')
        entry,templates=read_sources(inputs['index'])
        common={key:entry[key] for key in ('coordinates','condition','event','plan')}
        common.update(templates={k:ref(p) for k,p in templates.items()},analyzer=inputs['analyzer'],
                      protocol=inputs['protocol'])
    else:
        entry=read(checked(pair['entry']))
        require(entry['request']==ref(source),'wrong control event request')
        common={key:entry[key] for key in ('coordinates','condition','event','plan','libcharx','templates')}
    require(pair['event']==entry['event'] and entry['event']['id']==event,'wrong event measurement')
    windows = archive_windows(source, receipt.parent)
    require(read(checked(windows))['source'] == row['receipt'], 'waveform receipt mismatch')
    values = {side: {k: result['measurement'][k] for k in METRICS} for side,result in pair['results'].items()}
    require(row['energyJ'] == values['direct']['deembeddedEnergyJ'] and
            row['capacitanceF'] == values['direct']['effectiveCapacitanceF'], 'checkpoint differs')
    variant = request['sourceProvenance']['thresholdVariant']
    checked(variant['platformManifest'])
    height, factor = web['coordinate'].split('-')
    require(factor == {'0.95':'v095','1.05':'v105'}[variant['scale']], 'wrong threshold')
    common.update({key: request[key] for key in ('conditions','ngspice','spinit','modelSection')})
    physical = {key: request[key] for key in ('master','pins','asyncControl','gds','extractedNetlist')}
    data = dict(candidate=web['candidate'], qualification=web['qualification'], selected=selected['template'],
                publication=publication, comparison=row['receipt'], windows=windows,
                inputCharge=ref(receipt.parent/'input-charge.json'), physical=physical,
                thresholdManifest=variant['platformManifest'], measurements=values)
    return height, factor, common, models(request), data


def compare(points, event):
    common = None
    by_factor = {}
    records = {}
    for release, coverage in points:
        height, factor, setup, model, record = point(release, coverage, event)
        require(common is None or setup == common, 'different measurement conditions')
        common = setup
        identity = (model, record['thresholdManifest']['sha256'])
        require(by_factor.setdefault(factor, identity) == identity, 'different models at same factor')
        key = (height, factor)
        require(key not in records, 'duplicate coordinate')
        records[key] = record
    heights = ('h7','h9')
    require(set(records) == {(h,f) for h in heights for f in ('v095','v105')}, 'four coordinates required')
    low_model, high_model = (by_factor[f][0] for f in ('v095','v105'))
    low_lines, name, low_hash = low_model
    high_lines, other_name, high_hash = high_model
    require(name == other_name and low_hash != high_hash and
            [line.replace(low_hash, high_hash) for line in low_lines] == high_lines,
            'threshold comparison requires only the selected ordinary NFET file to differ')
    deltas = {}
    for h in heights:
        low, high = (records[h,f] for f in ('v095','v105'))
        require(low['physical'] == high['physical'], 'physical implementation changed within threshold pair')
        deltas[h] = {s: {k: high['measurements'][s][k]-low['measurements'][s][k] for k in METRICS}
                     for s in ('direct','independent')}
    interaction = {s:{k:deltas['h9'][s][k]-deltas['h7'][s][k] for k in METRICS} for s in deltas['h7']}
    return dict(event=event, setup=common, points={'-'.join(k):v for k,v in records.items()},
                highMinusLow=deltas, differenceOfDifferences=interaction)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--point', action='append', nargs=2, type=Path, required=True, metavar=('RELEASE','COVERAGE'))
    parser.add_argument('--event', default='C0,D0,Q0,S1/S_fall')
    args = parser.parse_args()
    save(args.output, compare(args.point,args.event))
