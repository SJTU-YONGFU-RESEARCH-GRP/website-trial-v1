"""Replay zero-input tie leakage and verify its preservation in each selected Liberty."""
import argparse
import hashlib
import json
import re
from pathlib import Path

from measured_characterization_v1 import bridge, references, same_metrics
from research_admission import checked
from static_char import MANIFEST_SCHEMA, parse_constant_liberty, require
from support_role_resolver import lib_groups


def verify_static(result_ref, selected, name, *, kernel=None):
    result = json.loads(checked(result_ref).read_text())
    a = result['artifacts']
    for ref in references(a):
        checked(ref)
    for key, filename in [('bridgeScriptSha256', 'static_char.py'), ('charBridgeKernelSha256', 'char_bridge.py'),
                          ('scanLibcharScriptSha256', '../dtco/scan_libchar.py')]:
        source = Path(__file__).parent / filename
        if kernel is not None and key != 'bridgeScriptSha256':
            source = checked(kernel['bridge' if key == 'charBridgeKernelSha256' else 'scanLibchar'])
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        require(a[key] == digest, 'static producer differs: ' + key)
    raw = a['characterizationConditionsCanonicalJson']
    require(hashlib.sha256(raw.encode()).hexdigest() == a['conditionsSha256'], 'conditions digest differs')
    config = json.loads(raw)
    cell, = config['cells']
    require(config['characterizationKind'] == 'static-tie' and config['staticReplicaCount'] == 1 and
            config['timingArcCount'] == config['externalCapacitiveLoadFarads'] == 0 and
            config['constant'] == int(cell['function']), 'static measurement domain differs')
    require(cell['name'] == name and cell['inputs'] == [] and cell['function'] in ('0', '1') and
            cell['truthTable'] == {'': int(cell['function'])}, 'constant function differs')
    manifest = json.loads(checked(a['scanLibcharManifest']).read_text())
    require(result['accepted'] is True and result['code'] == 'PASS' and
            manifest['schemaVersion'] == MANIFEST_SCHEMA and manifest['conditionsSha256'] == a['conditionsSha256']
            and manifest['timingArcCount'] == manifest['inputPinCount'] == 0 and manifest['staticReplicaCount'] == 1
            and manifest['libertySha256'] == a['scanLibcharLiberty']['sha256'], 'static manifest differs')
    require(manifest['cell'] == dict(name=name, constant=config['constant'], output=cell['output'],
                                     power=cell['power'], ground=cell['ground']) and
            manifest['conditions'] == dict(voltage=config['supplyVolts'], temperatureC=config['temperatureC'],
                                           constant=config['constant'], externalCapacitiveLoadFarads=0, timingArcCount=0)
            and manifest['sourceHashes'] == dict(staticCharProducerSha256=a['bridgeScriptSha256'],
                scanLibcharSha256=a['scanLibcharScriptSha256'], charBridgeKernelSha256=a['charBridgeKernelSha256']),
            'static manifest source or domain differs')
    key = bridge.metric_key(name, {'state': ''}, 'leakage')
    values = {}
    for label, ref, recorded, field in [('direct', 'directPathLiberty', 'directMetrics', 'directLeakageWatts'),
                                        ('reference', 'scanLibcharLiberty', 'libcharxMetrics', 'referenceLeakageWatts')]:
        text = checked(a[ref]).read_text()
        values[label] = {key: parse_constant_liberty(text, cell)['leakageWatts']}
        same_metrics(values[label], result['kpi_snapshot'][recorded])
        same_metrics(values[label], {key: manifest[field]})
    require(bridge.compare_metrics(values['direct'], values['reference'])['accepted'], 'leakage differs by more than 5%')
    final = checked(selected).read_text()
    for text in (final, checked(a['scanLibcharLiberty']).read_text(), checked(a['directPathLiberty']).read_text()):
        require(bridge.attribute(text, 'leakage_power_unit') == '1nW', 'leakage unit differs')
    body = lib_groups(checked(a['scanLibcharLiberty']).read_text(), 'cell')[name]
    target = lib_groups(final, 'cell')[name]
    # The exporter wraps the function declaration following direction. Keep all quoted contents intact.
    wrapped = re.sub(r'(direction : output;) function :', r'\1\n    function :', body, count=1)
    require(target in (body, wrapped), 'selected constant cell body differs')
    direct, reference = values['direct'][key], values['reference'][key]
    return dict(masters=[name], metricCount=1, result=result_ref, selectedLiberty=selected,
                directWatts=direct, referenceWatts=reference, timingArcs=0,
                maxRelativeDifference=abs(direct-reference)/max(direct,reference) if direct or reference else 0,
                scope='Unloaded settled leakage of a zero-input constant at the declared condition')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('release', type=Path)
    d = ap.parse_args().release
    rows = json.loads((d / 'archived-characterization-supply-replay.json').read_text())['cells']
    proofs = []
    for row in rows:
        report = json.loads(checked(row['report']).read_text())
        if 'charBridgeKernelSha256' not in report.get('artifacts', {}):
            continue
        manifest = json.loads((d / (row['point'] + '-support-report-plan-v1/candidate-manifest.json')).read_text())
        proofs.append(dict(point=row['point'], master=row['master'], **verify_static(row['report'], manifest['sources']['treatment']['liberty'], row['master'])))
    require(len(proofs) == 8 and len({(p['master'], p['point']) for p in proofs}) == 8, 'expected eight ties')
    print(json.dumps(proofs, indent=2))
