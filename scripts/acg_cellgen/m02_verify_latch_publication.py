"""Reopen the ordinary workflow's stored latch artifacts and verify measurement provenance."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import load, read, ref, save


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def published_extraction(template, artifacts):
    roles = ('extractedNetlist', 'extractionEvidence')
    if not any(role in artifacts for role in roles):
        return {}  # Prior workflows stored only the declared result and Liberty.
    stored = {}
    for role in roles:
        paths = artifacts.get(role, [])
        if len(paths) != 1:
            raise ValueError('Expected exactly one published '+role)
        stored[role] = ref(paths[0])
        if stored[role]['sha256'] != template[role]['sha256']:
            raise ValueError('Published sequential extraction differs from request: '+role)
    evidence = load(stored['extractionEvidence'])
    if (evidence['schemaVersion'] != 'acg.extracted-spice.v1' or evidence['status'] != 'PASS'
            or evidence['extractionScope'] != 'parasitic-rc' or evidence['parasiticsIncluded'] is not True
            or evidence['extractedNetlistSha256'] != stored['extractedNetlist']['sha256']):
        raise ValueError('Published extraction does not describe the measured source layout')
    if 'extractionGeometry' in artifacts:
        path, = artifacts['extractionGeometry']
        audit = read(path)
        layers = audit['layers']
        if (audit['schemaVersion'] != 'acg.sky130-row-geometry-equivalence.v1'
                or audit['source']['sha256'] != evidence['gdsSha256']
                or template['gds']['sha256'] not in (audit['source']['sha256'], audit['published']['sha256'])
                or not {'64/20','65/20','66/20','68/20'} <= layers.keys()
                or any(row['labelsMatch'] is not True or (key != '235/4' and row['xorEmpty'] is not True)
                       for key,row in layers.items())):
            raise ValueError('Published extraction geometry audit differs from measured layout')
        stored['extractionGeometry'] = ref(path)
    elif evidence['gdsSha256'] != template['gds']['sha256']:
        raise ValueError('Missing geometry audit from extracted source to measurement layout')
    return {'publishedExtraction': stored}


def paired_scope_matches(request, comparison):
    from sequential_bridge_contract import expected_metrics
    measured = 'measuredHighPulse' in request
    metrics = expected_metrics(request['contract'])
    compared = {key for key, meta in metrics.items() if measured or meta['identity'] != 'pulse_G_high'}
    return (comparison.get('measuredHighPulse') == request.get('measuredHighPulse')
            and comparison['unmeasuredLimits'] == ([] if measured else ['pulse_G_high'])
            and len(compared) == (44 if measured else 43)
            and comparison['relativeDifferences'].keys() == compared
            and comparison['eligibleForFlow'] is False)


def published_pulse(template, liberty):
    import math
    from m02_latch_isolation_control import verify_control
    from support_role_resolver import attr, lib_groups, one
    pulse = load(template['testedHighPulse'])
    if 'transparentControl' not in pulse:
        return {}  # Historical receipts used the earlier diagnostic protocol.
    control = verify_control(template['testedHighPulse'])
    text = liberty.read_text()
    if attr(text,'time_unit') != '1ns':
        raise ValueError('Unexpected published latch time units')
    cell = lib_groups(text,'cell')[template['cellName']]
    pin = lib_groups(cell,'pin')['GATE_N']
    from cts_arc_domain_v1 import timing_groups
    group, = [g for g in timing_groups(pin) if attr(g,'timing_type')=='min_pulse_width']
    table = lib_groups(group,'rise_constraint')['pulse_grid']
    value = float(one(r'values\s*\(\s*"([^"]+)"\s*\)\s*;',table,'isolation width'))
    if 'measuredHighPulse' in template:
        from m02_selected_latch_width_scan import verified_high_pulse
        from sequential_bridge_contract import expected_metrics
        metric, = [m for m in expected_metrics(template['contract']).values() if m.get('identity')=='pulse_G_high']
        measured,proof = verified_high_pulse(template,metric)
        if not math.isclose(value*1e-9,measured,rel_tol=1e-12):
            raise ValueError('Published pulse differs from measured limit')
        return dict(measuredHighPulse=proof, testedHighPulse=dict(widthSeconds=pulse['widthSeconds'],
                    boundary=pulse['boundary'],transparentControl=control))
    if not math.isclose(value*1e-9,pulse['widthSeconds'],rel_tol=1e-12,abs_tol=0):
        raise ValueError('Published isolation width differs from acquisition')
    return dict(testedHighPulse=dict(widthSeconds=pulse['widthSeconds'],boundary=pulse['boundary'],
                                    transparentControl=control))


def check(workflow, producer):
    receipt = read(workflow/'receipt.json')
    stages = receipt['workflow']['stages']
    if (receipt['workflow']['status'] != 'awaiting-qualification' or
            [s['kind'] for s in stages] != ['generate','model-variant','lef','pv','char-bridge'] or
            any(s['status'] != 'succeeded' for s in stages)):
        raise ValueError('Incomplete latch workflow')
    root = Path(receipt['storageRoot']).resolve(strict=True)
    artifacts = {}
    for stage in stages:
        for item in stage['artifacts']:
            p = (root/item['relativePath']).resolve(strict=True)
            if root not in p.parents or digest(p) != item['storedSha256'] or item['sha256'] != item['storedSha256']:
                raise ValueError('Stored artifact differs: '+item['relativePath'])
            if 'sizeBytes' in item and (type(item['sizeBytes']) is not int or item['sizeBytes'] != p.stat().st_size):
                raise ValueError('Stored artifact size differs: '+item['relativePath'])
            artifacts.setdefault(item['role'],[]).append(p)
    def one(role):
        value, = artifacts[role]
        return value
    catalog = load(receipt['catalog'])
    entry, = [c for c in catalog['cells'] if c['id']==receipt['cell']]
    cfg = load(entry['config'])
    if entry['config']['sha256'] != receipt['configSha256'] or entry['function'] != 'LATCH_N':
        raise ValueError('Published config differs')
    manifest = read(producer/'manifest.json')
    template = load(manifest['inputRequest'])
    char = read(one('characterization'))
    scale = receipt['identity']['variables']['vth0Scale']
    variant = read(one('modelVariant'))
    if float(variant['scale']) != scale:
        raise ValueError('Published model coordinate differs')
    target = cfg['charRuntime']['bridgeTemplate']
    if scale != 1:
        target = cfg['charRuntime']['coordinateTemplates'][variant['scale']]
        if digest(one('modelVariant')) != template['sourceProvenance']['thresholdVariant']['platformManifest']['sha256']:
            raise ValueError('Published threshold does not match measured threshold')
    if (not char['accepted'] or char['records'] != 44 or char['records'] != manifest['recordCount']
            or digest(one('liberty')) != digest(producer/'candidate.lib')
            or char['request']['sha256'] != manifest['inputRequest']['sha256']
            or target['sha256'] != char['request']['sha256']):
        raise ValueError('Stored latch Liberty or measurement binding differs')
    manifest_attachment = {}
    if 'charManifest' in artifacts:
        stored = ref(one('charManifest'))
        document = load(stored)
        if (stored['sha256'] != char['manifest']['sha256']
                or document['producer'] != cfg['charRuntime']['latchProducer']
                or document['inputRequest']['sha256'] != target['sha256']
                or document['outputs']['liberty']['sha256'] != digest(one('liberty'))):
            raise ValueError('Stored latch manifest differs from the published measurement')
        manifest_attachment['publishedManifest'] = stored
    if char.get('pairedViews') or any(role in artifacts for role in ('directLiberty','independentLiberty','pathComparison')):
        if char.get('pairedViews') is not True or 'publishedManifest' not in manifest_attachment:
            raise ValueError('Missing published paired-view declaration')
        comparison = read(one('pathComparison'))
        replay = read(producer/'paired'/'comparison.json')
        for field in ('pathRecords', 'relativeDifferences'):
            if comparison[field] != replay[field]:
                raise ValueError('Published latch comparison differs from producer replay: '+field)
        bindings = document['pathComparison']
        for role,key in [('pathComparison','comparison'),('directLiberty','direct'),('independentLiberty','independent')]:
            stored = ref(one(role))
            if stored['sha256'] != bindings[key]['sha256']:
                raise ValueError('Paired artifact differs from the stored latch manifest: '+role)
            if key != 'comparison' and (stored['sha256'] != comparison['views'][key]['sha256']
                    or stored['sha256'] != digest(producer/'paired'/(key+'.lib'))):
                raise ValueError('Paired Liberty differs from independent producer replay')
        if (comparison['request']['sha256'] != target['sha256'] or comparison['eligibleForFlow'] is not False
                or not paired_scope_matches(template,comparison)):
            raise ValueError('Invalid published latch comparison scope')
        manifest_attachment['pairedViews'] = {role:ref(one(role)) for role in ('pathComparison','directLiberty','independentLiberty')}
    evidence = read(one('lefEvidence'))
    gds = digest(one('gds'))
    lef = digest(one('lef'))
    if (not read(one('pv'))['pass'] or evidence['gdsSha256'] != gds or evidence['lefSha256'] != lef
            or lef != template['lef']['sha256'] or evidence['subckt'] != template['cellName']):
        raise ValueError('Stored physical views differ')
    if gds != template['gds']['sha256']:
        audit_path = workflow/'published-geometry.json'
        subprocess.run(['klayout','-b','-r',str(Path(__file__).with_name('m02_compare_row_layouts.py')),
                        '-rd','source_gds='+template['gds']['path'],'-rd','published_gds='+str(one('gds')),
                        '-rd','output='+str(audit_path.resolve())],check=True)
        audit = read(audit_path)
        if (audit['source'] != template['gds'] or audit['published']['sha256'] != gds
                or not all(row['xorEmpty'] and row['labelsMatch'] for row in audit['layers'].values())):
            raise ValueError('Published latch shape or label differs')
    return dict(cell=receipt['cell'],scale=scale,records=char['records'],verifiedArtifactCount=sum(map(len,artifacts.values())),
                request=target['sha256'],gds=gds,lef=lef,liberty=digest(one('liberty')),
                **manifest_attachment, **published_extraction(template,artifacts), **published_pulse(template,one('liberty')))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('workflow',type=Path)
    p.add_argument('producer',type=Path)
    p.add_argument('output',type=Path)
    a=p.parse_args()
    save(a.output.resolve(),check(a.workflow,a.producer))
