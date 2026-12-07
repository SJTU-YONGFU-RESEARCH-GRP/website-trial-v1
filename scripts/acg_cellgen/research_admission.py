#!/usr/bin/env python3
"""Scoped pre-run research evidence verifier. No simulator or shell invocation.

Selected interfaces and platform-backed measured characterization have proof parsers.
Other producers remain explicit capabilities, never trusted booleans.
Post-run consumption/route/PG/PPA is deliberately outside pre-run admission.
"""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

SCHEMA = 'acg.paired-research-admission.v1'
CAPABILITIES = ('selectedInterface', 'geometryPhysical', 'measuredCharacterization', 'sitePdn')
SOURCES = ('research_admission.py', 'support_role_materializer_v2.py', 'support_role_resolver.py','research_physical_registry.py')
COMMON = {'rtl','sdc','toolchain','flow','technology','gds','masterList','activity'}

def exact(value, keys, label):
    if type(value) is not dict or set(value) != set(keys):
        raise ValueError(label + ': invalid keys')
    return value

def checked(ref, limit=2*1024*1024*1024):
    exact(ref, ('path','sha256'), 'file reference')
    p = Path(ref['path'])
    if not p.is_absolute() or str(p.resolve(strict=True)) != str(p):
        raise ValueError('noncanonical reference: '+str(p))
    if type(ref['sha256']) is not str or len(ref['sha256']) != 64 or any(c not in '0123456789abcdef' for c in ref['sha256']):
        raise ValueError('invalid hash')
    with p.open('rb') as f:
        before = p.stat()
        if not p.is_file() or not 0 < before.st_size <= limit:
            raise ValueError('invalid file size: '+str(p))
        h = hashlib.sha256()
        for block in iter(lambda:f.read(1024*1024),b''):
            h.update(block)
        after = p.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ctime_ns) != (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or h.hexdigest() != ref['sha256']:
        raise ValueError('file changed: '+str(p))
    return p

def read_json(ref):
    return json.loads(checked(ref,2*1024*1024).read_text())

def validate_plan(plan):
    exact(plan, ('schemaVersion','common','branches'), 'plan')
    if plan['schemaVersion'] != 'acg.paired-ibex-plan.v1':
        raise ValueError('invalid plan schema')
    exact(plan['common'],COMMON,'common plan')
    exact(plan['branches'],('reference','treatment'),'branches')
    for branch in plan['branches'].values():
        exact(branch,('liberty','lef'),'only Liberty/LEF may vary')
    for ref in list(plan['common'].values())+[ref for b in plan['branches'].values() for ref in b.values()]:
        checked(ref)

def validate_scope(scope):
    exact(scope,('kind','vector','condition','placement'),'scope')
    if scope['kind'] != 'fixed-research-vector':
        raise ValueError('unsupported scope')
    vector=read_json(scope['vector'])
    exact(vector,('schemaVersion','planSha256','parameters'),'architecture vector')
    if vector['schemaVersion']!='acg.research-architecture-vector.v1':raise ValueError('unsupported architecture vector')
    params=exact(vector['parameters'],('heightTracks','accessCount','accessPhase','arrangement','nfetVth0Scale'),'vector parameters')
    for key,minimum in (('heightTracks',1),('accessCount',1),('accessPhase',0)):
        if type(params[key]) is not int or params[key]<minimum:raise ValueError('invalid architecture '+key)
    if type(params['arrangement']) is not str or not params['arrangement'].strip():raise ValueError('explicit arrangement required')
    if type(params['nfetVth0Scale']) not in (float,int) or not math.isfinite(params['nfetVth0Scale']) or params['nfetVth0Scale']<=0:raise ValueError('invalid vth scale')
    c = exact(scope['condition'],('processCorner','temperatureC','vddV','vssV'),'condition')
    if type(c['processCorner']) is not str or not c['processCorner'].strip():
        raise ValueError('explicit process corner required')
    for key in ('temperatureC','vddV','vssV'):
        if type(c[key]) not in (int,float) or not math.isfinite(c[key]):
            raise ValueError('finite condition required')
    if c['vddV'] <= c['vssV']:
        raise ValueError('positive supply required')
    p = exact(scope['placement'],('orientations','trackPhase'),'placement scope')
    if type(p['orientations']) is not list or not p['orientations'] or len(set(p['orientations'])) != len(p['orientations']) or not set(p['orientations']) <= {'R0','MX','MY','R180'}:
        raise ValueError('explicit supported orientation scope required')
    if type(p['trackPhase']) is not str or not p['trackPhase'].strip():
        raise ValueError('explicit track phase required')

def verify_sources(sources):
    if type(sources) is not list or len(sources) != len(SOURCES):
        raise ValueError('complete verifier source closure required')
    for name, ref in zip(SOURCES,sources):
        if checked(ref) != Path(__file__).resolve().with_name(name):
            raise ValueError('unexpected verifier source')
    return sources

def selected_interface(evidence, branch, plan, policies):
    exact(evidence,('kind','masters'),'selected interface')
    if evidence['kind'] != 'selected-interface.v1':
        raise ValueError('unsupported selected interface producer')
    from support_role_materializer_v2 import materialize
    from support_role_resolver import lef_blocks,lib_groups,ROLES
    lib = checked(plan['branches'][branch]['liberty'],64*1024*1024).read_text()
    lef = checked(plan['branches'][branch]['lef'],64*1024*1024).read_text()
    tech = checked(policies['technologyLef'],64*1024*1024).read_text()
    policy = read_json(policies['rolePolicy'])
    flow = read_json(policies['flowPolicy'])
    exact(flow,('schemaVersion','cts','antenna'),'flow policy')
    if flow['schemaVersion'] != 'acg.support-flow-policy.v1' or flow['cts'] != 'required' or flow['antenna'] not in ('required','disabled-by-frozen-flow'):
        raise ValueError('unsupported common stage policy')
    need = {'cts_buffer','cts_inverter'} | ({'antenna'} if flow['antenna']=='required' else set())
    if not need <= set(policy.get('requiredRoles',[])):
        raise ValueError('missing common required roles')
    result,_ = materialize(tech,lef,lib,policy)
    roles = {k:[{f:p[f] for f in ('cell','pin','inputPin')} for p in v] for k,v in result['roles'].items()}
    catalog = read_json(plan['common']['masterList'])
    exact(catalog,('schemaVersion','commonGdsSha256','branches'),'master catalog')
    if catalog['schemaVersion'] != 'acg.paired-support-master-catalog.v1' or catalog['commonGdsSha256'] != plan['common']['gds']['sha256']:
        raise ValueError('common GDS catalog mismatch')
    exact(catalog['branches'],('reference','treatment'),'catalog branches')
    norm=lambda x:json.dumps(x,sort_keys=True)
    for key,entry in catalog['branches'].items():
        exact(entry,('liberty','lef','roles'),'catalog branch')
        if any(entry[k] != plan['branches'][key][k] for k in ('liberty','lef')):
            raise ValueError('catalog selected branch mismatch')
        exact(entry['roles'],ROLES,'catalog roles')
    if norm(catalog['branches'][branch]['roles']) != norm(roles):
        raise ValueError('derived roles differ from selected catalog')
    libs,lefs = lib_groups(lib,'cell'),lef_blocks(lef,'MACRO')
    masters = sorted(set(libs)|{p['cell'] for v in roles.values() for p in v})
    if type(evidence['masters']) is not list or evidence['masters'] != masters or not set(masters) <= set(lefs):
        raise ValueError('exact selected master interface closure differs')
    return {'masters':masters,'roles':roles,'makeBindings':result['makeBindings'],
            'scope':'Parsed selected interfaces and role functions only; no GDS geometry or measurement qualification'}


class MissingCharacterization(ValueError):
    """A trusted platform input or selected-cell measurement is absent."""


def official_source(record, plan, branch, scope, parser_sources):
    installed = Path(__file__).resolve().parent / 'official_library_source_v1.py'
    if 'officialLibrary' not in parser_sources:
        raise MissingCharacterization('official source parser authority absent')
    if checked(parser_sources['officialLibrary']) != installed:
        raise ValueError('unexpected installed official source parser')
    import official_library_source_v1 as official
    if Path(official.__file__).resolve() != installed:
        raise ValueError('foreign official source parser')
    result = official.verify_official_source(record, plan, branch, scope)
    result.update(origin='official-library-provenance', measured=False)
    checked(parser_sources['officialLibrary'])
    return result


def official_cell_copies(selected_ref, source_ref):
    """Require actual selected nominal context as well as unchanged cell bodies."""
    from decimal import Decimal
    from support_role_resolver import lib_groups, attr
    libraries = []
    for ref in (selected_ref, source_ref):
        groups=lib_groups(checked(ref).read_text(),'library')
        if len(groups)!=1:raise ValueError('one selected Liberty library required')
        libraries.append(next(iter(groups.values())))
    def nominal(body):
        unit=re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*(V|mV|uV)',attr(body,'voltage_unit'))
        if not unit:raise ValueError('unsupported selected nominal voltage unit')
        scale=Decimal(unit[1])*{'V':Decimal(1),'mV':Decimal('.001'),'uV':Decimal('.000001')}[unit[2]]
        return (Decimal(attr(body,'nom_voltage'))*scale,Decimal(attr(body,'nom_temperature')))
    if nominal(libraries[0])!=nominal(libraries[1]):raise ValueError('selected official nominal condition differs')
    return tuple(lib_groups(body,'cell') for body in libraries)


def official_characterization(evidence, branch, plan, scope, registry_ref):
    exact(evidence, ('kind','record'), 'official source request')
    if evidence['kind']!='official-library-provenance.v1':raise ValueError('unsupported official source kind')
    if registry_ref is None: raise MissingCharacterization('official source registry absent')
    registry = read_json(registry_ref)
    if registry.get('schemaVersion') != 'acg.platform-workflow-characterization-registry.v1':
        raise ValueError('unsupported official source registry')
    records = [r for r in registry.get('officialBaselines',[]) if r.get('id') == evidence['record']]
    if len(records) != 1: raise MissingCharacterization('unique official source record absent')
    proof = official_source(records[0], plan, branch, scope, registry['parserSources'])
    checked(registry_ref)
    return proof


def measured_characterization(evidence, branch, plan, scope, registry_ref=None):
    """Consume server-pinned workflow artifacts; candidate IDs confer no trust.

    Registry creation/owner/job authorization belongs to the server resolver.
    This boundary replays its exact bytes, scientific conditions and libraries.
    It establishes selected-Liberty coverage only, never raw-process authority
    from a candidate's PASS flag or coverage of unmeasured operating domains.
    """
    exact(evidence, ('kind', 'records'), 'measured characterization')
    if evidence['kind'] != 'workflow-measured-characterization.v1':
        raise ValueError('unsupported measured characterization kind')
    ids = evidence['records']
    if (type(ids) is not list or not ids or
            any(type(x) is not str or not x for x in ids) or len(set(ids)) != len(ids)):
        raise ValueError('unique measured record IDs required')
    if registry_ref is None:
        raise MissingCharacterization('platform characterization registry absent')
    registry = read_json(registry_ref)
    exact(registry, ('schemaVersion', 'parserSources', 'records') + tuple(k for k in ('officialBaselines','workflowInputs','antennaLoad','archivedProducer') if k in registry), 'characterization registry')
    if registry['schemaVersion'] != 'acg.platform-workflow-characterization-registry.v1' or type(registry['records']) is not list:
        raise ValueError('unsupported characterization registry')
    parser_sources = exact(registry['parserSources'], ('measuredCharacterization', 'bridge', 'scanLibchar') + tuple(k for k in ('officialLibrary','staticChar','staticReplay','antennaReplay') if k in registry['parserSources']), 'measurement parser sources')
    installed = Path(__file__).resolve().parent
    parser_paths = {'measuredCharacterization': installed / 'measured_characterization_v1.py',
                    'bridge': installed / 'char_bridge.py', 'scanLibchar': installed.parent / 'dtco/scan_libchar.py'}
    if 'antennaLoad' in registry or 'antennaReplay' in parser_sources:
        parser_paths['antennaReplay']=installed / 'm02_bind_antenna_load.py'
    if 'staticChar' in parser_sources or 'staticReplay' in parser_sources:
        parser_paths.update(staticChar=installed / 'static_char.py', staticReplay=installed / 'm02_replay_static_ties.py')
    for key, path in parser_paths.items():
        if checked(parser_sources[key]) != path:
            raise ValueError('unexpected installed measurement parser: ' + key)
    records = {}
    for record in registry['records']:
        exact(record, ('id', 'workflowInputs', 'workflowId', 'selectedLiberty', 'condition', 'result', 'expected'), 'characterization record')
        key = record['id']
        if type(key) is not str or not key or key in records:
            raise ValueError('duplicate or invalid platform record ID')
        records[key] = record
    from support_role_resolver import lib_groups
    import measured_characterization_v1 as measured
    loaded = {'measuredCharacterization': measured, 'bridge': measured.bridge, 'scanLibchar': measured.bridge.scan}
    for key, module in loaded.items():
        if Path(module.__file__).resolve() != parser_paths[key]:
            raise ValueError('foreign loaded measurement parser: ' + key)
        checked(parser_sources[key])
    verify_bridge = measured.verify_bridge
    selected_ref = plan['branches'][branch]['liberty']
    selected = set(lib_groups(checked(selected_ref).read_text(), 'cell'))
    if not selected:
        raise ValueError('selected Liberty has no cells')
    seen, proofs, controls, retained = set(), [], [], [registry_ref, selected_ref]
    for key in ids:
        if key not in records:
            raise MissingCharacterization('platform characterization record absent: ' + key)
        r = records[key]
        if r['selectedLiberty'] != selected_ref or r['condition'] != scope['condition']:
            raise ValueError('selected library or scoped condition differs')
        workflow = read_json(r['workflowInputs'])
        if (workflow.get('schemaVersion') != 'acg.candidate-workflow-inputs.v1' or
                type(workflow.get('ownerId')) is not str or not workflow['ownerId'] or
                type(workflow.get('cells')) is not list):
            raise ValueError('server workflow inputs required')
        matches = [c for c in workflow['cells'] if c.get('workflowId') == r['workflowId']]
        if len(matches) != 1:
            raise ValueError('unique bound workflow cell required')
        cell = matches[0]
        if branch == 'treatment':
            vector = read_json(scope['vector'])['parameters']
            variables = {'cell_height_tracks': vector['heightTracks'], 'pin_access_count': vector['accessCount'],
                         'pin_offset_phase': vector['accessPhase'], 'tx_arrangement': vector['arrangement'],
                         'vth0Scale': vector['nfetVth0Scale']}
            def matches_variables(value):
                return (type(value) is dict and set(value) == set(variables) and
                        all(type(value[k]) is int and value[k] == variables[k] for k in ('cell_height_tracks', 'pin_access_count', 'pin_offset_phase')) and
                        type(value['tx_arrangement']) is str and value['tx_arrangement'] == variables['tx_arrangement'] and
                        type(value['vth0Scale']) in (int, float) and value['vth0Scale'] == variables['vth0Scale'])
            if not matches_variables(workflow.get('variables')) or not matches_variables(cell.get('identity', {}).get('variables')):
                raise ValueError('workflow variables differ from treatment architecture vector')
            retained.append(scope['vector'])
        unapplied = workflow.get('unappliedControls', [])
        if type(unapplied) is not list or any(type(x) is not str for x in unapplied):
            raise ValueError('invalid workflow unapplied control inventory')
        controls.append({'workflowId': r['workflowId'], 'unappliedControls': unapplied})
        expected = exact(r['expected'], ('conditions', 'gds', 'extractedNetlist', 'producerSources'), 'measurement expectation')
        checked(cell['gds']); checked(expected['gds'])
        if cell['gds']['sha256'] != expected['gds']['sha256'] or cell['evidence']['characterization'] != r['result']:
            raise ValueError('workflow measurement/GDS binding differs')
        conditions = expected['conditions']
        if (conditions.get('temperatureC') != scope['condition']['temperatureC'] or
                conditions.get('supplyVolts') != scope['condition']['vddV'] - scope['condition']['vssV']):
            raise ValueError('measurement supply/temperature differs from scope')
        # The registry supplies the process-corner/model-closure authority; the
        # bridge additionally requires exact conditions and model-source hashes.
        result = read_json(r['result'])
        artifacts = result['artifacts']
        checked(artifacts['scanLibcharLiberty']); checked(cell['liberty'])
        if artifacts['scanLibcharLiberty']['sha256'] != cell['liberty']['sha256']:
            raise ValueError('workflow Liberty differs from measured output')
        extraction = read_json(artifacts['extractionEvidence'])
        if (extraction.get('schemaVersion') != 'acg.extracted-spice.v1' or
                extraction.get('status') != 'PASS' or extraction.get('extractionScope') != 'parasitic-rc' or
                extraction.get('parasiticsIncluded') is not True or
                extraction.get('gdsSha256') != expected['gds']['sha256'] or
                extraction.get('extractedNetlistSha256') != expected['extractedNetlist']['sha256']):
            raise ValueError('RC extraction evidence differs')
        static_verifier = None
        if conditions.get('characterizationKind') == 'static-tie':
            kernels = [parser_sources]
            if 'archivedProducer' in registry:
                kernels.append(exact(registry['archivedProducer'], ('bridge', 'scanLibchar'), 'archived producer'))
            kernel = next((pair for pair in kernels
                           if pair['bridge']['sha256'] == artifacts.get('charBridgeKernelSha256')
                           and expected['producerSources'] == {'bridge': parser_sources.get('staticChar'),
                                                               'scanLibchar': pair['scanLibchar']}), None)
            if 'staticReplay' not in parser_sources or kernel is None:
                raise ValueError('static characterization authority differs')
            checked(kernel['bridge'])
            checked(kernel['scanLibchar'])
            import m02_replay_static_ties as static
            if Path(static.__file__).resolve() != checked(parser_sources['staticReplay']):
                raise ValueError('static replay module differs')
            from functools import partial
            static_verifier = partial(static.verify_static, kernel=kernel)
        proof = verify_bridge(r['result'], selected_ref, expected, plan['branches'][branch].get('lef'), static_verifier)
        masters = set(proof['masters'])
        if masters != {cell['masterName']} or masters != {c['name'] for c in conditions['cells']}:
            raise ValueError('workflow/master measurement coverage differs')
        if not masters <= selected or seen & masters:
            raise ValueError('extra or duplicate measured master')
        seen.update(masters); proofs.append(proof)
        retained.extend([r['workflowInputs'], r['result'], artifacts['extractionEvidence'], cell['liberty'], cell['gds']])
    if branch=='treatment' and 'antennaLoad' in registry:
        import m02_bind_antenna_load as antenna_load
        if Path(antenna_load.__file__).resolve()!=checked(parser_sources['antennaReplay']):
            raise ValueError('Unexpected antenna parser')
        proof=antenna_load.verify_selected(registry['antennaLoad'],plan,scope['condition'])
        names=set(proof['masters'])
        if len(names)!=1 or not names<=selected or seen & names:
            raise ValueError('Invalid antenna measurement coverage')
        seen.update(names); proofs.append(proof); retained.append(registry['antennaLoad'])
    inherited = []
    if branch == 'treatment' and selected - seen:
        workflow_names = set()
        if registry.get('officialBaselines'):
            if 'workflowInputs' not in registry:raise MissingCharacterization('official inheritance requires full server workflow selection')
            snapshot=read_json(registry['workflowInputs'])
            if snapshot.get('schemaVersion')!='acg.candidate-workflow-inputs.v1' or not snapshot.get('ownerId') or type(snapshot.get('cells')) is not list:raise ValueError('invalid inherited workflow selection')
            workflow_names.update(c['masterName'] for c in snapshot['cells'])
            retained.append(registry['workflowInputs'])
        for record in records.values():
            if record['selectedLiberty'] != selected_ref:continue
            for cell in read_json(record['workflowInputs']).get('cells', []):
                workflow_names.add(cell['masterName'])
        for baseline in registry.get('officialBaselines', []):
            proof = official_source(baseline, plan, 'reference', scope, parser_sources)
            selected_cells, source_cells = official_cell_copies(selected_ref, proof['sourceLiberty'])
            names = {n for n in selected - seen if n not in workflow_names and n in source_cells and selected_cells[n].split() == source_cells[n].split()}
            seen.update(names)
            if names: inherited.append({'origin':'official-library-provenance','measurementPerformed':False,'masters':sorted(names),'proof':proof})
    if seen != selected:
        raise MissingCharacterization('selected Liberty measurements absent: ' + ','.join(sorted(selected - seen)))
    for ref in [*retained, *parser_sources.values()]: checked(ref)
    return {'kind': 'workflow-measured-characterization.v1', 'masters': sorted(seen),
            'selectedLiberty': selected_ref, 'registry': registry_ref, 'records': ids,
            'metricCount': sum(p['metricCount'] for p in proofs),
            'maxRelativeDifference': max(p['maxRelativeDifference'] for p in proofs),
            'relativeDifferenceLimit': 0.05, 'measurements': proofs, 'inheritedOfficialSources': inherited, 'parserSources': parser_sources, 'workflowControls': controls,
            'controlApplication': 'Variable identity is checked; applied geometry/model controls require their separate producer proofs',
            'scope': 'Selected Liberty coverage combines measured generated cells at declared conditions/axes with separately identified unchanged official-source cells; other capabilities and post-run consumption remain separate'}


class MissingWorkflowGeometry(ValueError):
    pass


def workflow_geometry(evidence, branch, plan, masters, scope, registry_ref=None):
    if registry_ref is None:
        raise MissingWorkflowGeometry('platform workflow physical registry absent')
    registry = read_json(registry_ref)
    exact(registry, ('schemaVersion','parserSources','records'), 'workflow physical registry')
    if registry['schemaVersion'] != 'acg.platform-workflow-physical-registry.v1':
        raise ValueError('unsupported workflow physical registry')
    source_names = {'geometry':'research_workflow_physical_v1.py','gds':'common_gds_assembly.py',
                    'gdsInputs':'physical_bringup_prepare.py','resolver':'support_role_resolver.py'}
    if 'officialLibrary' in registry['parserSources']: source_names['officialLibrary']='official_library_source_v1.py'
    if 'supportMacro' in registry['parserSources']: source_names['supportMacro']='m02_support_macro_equivalence.py'
    if 'officialGeometry' in registry['parserSources']: source_names['officialGeometry']='m02_official_geometry_source.py'
    if 'sourceFrame' in registry['parserSources']: source_names['sourceFrame']='m02_align_candidate_frames.py'
    if 'supportRows' in registry['parserSources']:
        source_names.update(supportRows='m02_support_row_sources.py',supportReader='m02_support_report_readback.py',
                            supportMembership='m02_support_candidate_membership.py')
    sources = exact(registry['parserSources'], source_names, 'geometry parser sources')
    installed = Path(__file__).resolve().parent
    for key, name in source_names.items():
        if checked(sources[key]) != installed / name:
            raise ValueError('unexpected installed geometry parser: ' + key)
    import research_workflow_physical_v1 as geometry
    if Path(geometry.__file__).resolve() != installed / source_names['geometry']:
        raise ValueError('foreign loaded geometry parser')
    try:
        return geometry.selected_geometry(evidence, plan, branch, masters, registry_ref, scope)
    except geometry.MissingPhysical as e:
        raise MissingWorkflowGeometry(str(e)) from e


def reference_site_scope(config, branch, plan, masters, roles):
    if branch != 'reference' or plan['branches'][branch]['liberty']['sha256'] != 'ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9':
        raise ValueError('SITE/PG use policy requires the official SKY130HD reference Liberty')
    if config['sha256'] != '1a36b8fbd58ee4b6b961bc14f3ca44e7b44a4ea47faf6f116f827eb5177509d5':
        raise ValueError('Unknown SITE/PG platform use policy')
    contents = checked(config).read_text().replace(chr(92) + '\n', ' ')
    prefix = 'export DONT_USE_CELLS += '
    definition, = [line[len(prefix):] for line in contents.splitlines() if line.startswith(prefix)]
    excluded = set(definition.split())
    if any(role['cell'] in excluded for entries in roles.values() for role in entries):
        raise ValueError('Official use policy excludes a required support role')
    return [name for name in masters if name not in excluded]


def workflow_site_pdn(evidence, branch, plan, masters, scope, policies, registry_ref, sources, roles=None):
    keys = ('kind','request','usePolicy') if 'usePolicy' in evidence else ('kind','request')
    exact(evidence, keys, 'SITE/PG capability')
    if 'usePolicy' in evidence:
        if roles is None: raise ValueError('Missing derived support roles')
        masters = reference_site_scope(evidence['usePolicy'], branch, plan, masters, roles)
    if evidence['kind'] != 'workflow-site-pdn.v1': raise ValueError('unsupported SITE/PG producer')
    if registry_ref is None or sources is None: raise MissingWorkflowGeometry('platform SITE/PG authority absent')
    names={'scoped':'research_site_pdn_scoped_v1.py','geometry':'research_site_pdn_geometry_v1.py','common':'common_site_pdn.py'}
    exact(sources,names,'SITE/PG parser sources')
    installed=Path(__file__).resolve().parent
    for key,name in names.items():
        if checked(sources[key]) != installed / name: raise ValueError('unexpected installed SITE/PG parser: '+key)
    request=evidence['request']
    if type(request) is not dict or request.get('technologyLef') != policies['technologyLef'] or request.get('selectedLef') != plan['branches'][branch]['lef'] or request.get('commonGds') != plan['common']['gds'] or request.get('selectedMasters') != masters:
        raise ValueError('SITE/PG selected plan inputs differ')
    if scope['placement']['orientations'] != ['R0']:
        raise ValueError('SITE/PG only supports R0 scope')
    import research_site_pdn_scoped_v1 as site
    import research_site_pdn_geometry_v1 as geo
    import common_site_pdn as common
    for module,key in ((site,'scoped'),(geo,'geometry'),(common,'common')):
        if Path(module.__file__).resolve() != installed / names[key]: raise ValueError('foreign loaded SITE/PG parser')
    result=site.verify(request,registry_ref,expected_registry_sha256=registry_ref['sha256'])
    for ref in sources.values(): checked(ref)
    return result


def verify_admission(admission_ref, plan_ref, physical_registry=None, characterization_registry=None, geometry_registry=None, site_registries=None, site_sources=None):
    plan = read_json(plan_ref)
    validate_plan(plan)
    doc = read_json(admission_ref)
    exact(doc,('schemaVersion','plan','scope','policies','verifierSources','branches'),'admission')
    if doc['schemaVersion'] != SCHEMA or doc['plan'] != plan_ref:
        raise ValueError('admission plan binding mismatch')
    validate_scope(doc['scope'])
    if read_json(doc['scope']['vector'])['planSha256'] != plan_ref['sha256']:raise ValueError('architecture vector plan mismatch')
    verify_sources(doc['verifierSources'])
    policies = exact(doc['policies'],('technologyLef','rolePolicy','flowPolicy'),'policies')
    for ref in policies.values(): checked(ref)
    exact(doc['branches'],('reference','treatment'),'admission branches')
    checks = []
    for branch,value in doc['branches'].items():
        exact(value,('liberty','lef','capabilities'),'branch evidence')
        if any(value[k] != plan['branches'][branch][k] for k in ('liberty','lef')):
            raise ValueError('selected branch evidence binding mismatch')
        caps = value['capabilities']
        if type(caps) is not dict or not set(caps) <= set(CAPABILITIES):
            raise ValueError('unknown capability')
        for capability in CAPABILITIES:
            item = {'branch':branch,'capability':capability}
            if capability not in caps:
                item.update(status='missing',reason='candidate-bound evidence absent')
            elif capability == 'selectedInterface':
                try:
                    item.update(status='pass',proof=selected_interface(caps[capability],branch,plan,policies))
                except (ValueError,KeyError,TypeError) as e:
                    item.update(status='mismatch',reason=str(e))
            elif capability == 'measuredCharacterization' and isinstance(caps[capability],dict) and caps[capability].get('kind') == 'workflow-measured-characterization.v1':
                try:
                    item.update(status='pass',proof=measured_characterization(caps[capability],branch,plan,doc['scope'],characterization_registry))
                except MissingCharacterization as e:
                    item.update(status='missing',reason=str(e))
                except (ValueError,KeyError,TypeError,OSError) as e:
                    item.update(status='mismatch',reason=str(e))
            elif capability == 'measuredCharacterization' and isinstance(caps[capability],dict) and caps[capability].get('kind') == 'official-library-provenance.v1':
                try:
                    item.update(status='pass',proof=official_characterization(caps[capability],branch,plan,doc['scope'],characterization_registry))
                except MissingCharacterization as e:
                    item.update(status='missing',reason=str(e))
                except (ValueError,KeyError,TypeError,OSError) as e:
                    item.update(status='mismatch',reason=str(e))
            elif capability == 'sitePdn' and isinstance(caps[capability],dict) and caps[capability].get('kind') == 'workflow-site-pdn.v1':
                try:
                    interface=selected_interface(caps.get('selectedInterface'),branch,plan,policies)
                    item.update(status='pass',proof=workflow_site_pdn(caps[capability],branch,plan,interface['masters'],doc['scope'],policies,site_registries.get(branch) if site_registries else None,site_sources,interface['roles']))
                except MissingWorkflowGeometry as e:
                    item.update(status='missing',reason=str(e))
                except (ValueError,KeyError,TypeError,OSError) as e:
                    item.update(status='mismatch',reason=str(e))
            elif capability == 'geometryPhysical' and isinstance(caps[capability],dict) and caps[capability].get('kind') == 'workflow-physical.v1':
                try:
                    interface=selected_interface(caps.get('selectedInterface'),branch,plan,policies)
                    item.update(status='pass',proof=workflow_geometry(caps[capability],branch,plan,interface['masters'],doc['scope'],geometry_registry))
                except MissingWorkflowGeometry as e:
                    item.update(status='missing',reason=str(e))
                except (ValueError,KeyError,TypeError,OSError) as e:
                    item.update(status='mismatch',reason=str(e))
            elif capability == 'geometryPhysical' and isinstance(caps[capability],dict) and caps[capability].get('kind') in ('registered-physical.v1','registered-latch-physical.v1'):
                from research_physical_registry import selected_geometry,MissingPhysical
                try:
                    interface=selected_interface(caps.get('selectedInterface'),branch,plan,policies)
                    item.update(status='pass',proof=selected_geometry(caps[capability],plan,branch,interface['masters'],physical_registry,doc['scope']))
                except MissingPhysical as e:
                    item.update(status='missing',reason=str(e))
                except (ValueError,KeyError,TypeError) as e:
                    item.update(status='mismatch',reason=str(e))
            else:
                # No accepted parser presently authenticates these producers.
                # A receipt saying PASS or eligibleForFlow cannot fill the gap.
                item.update(status='unsupported',reason='No reviewed artifact proof parser for '+capability)
            checks.append(item)
    # Rehash after parsing; do not grant authority to the artifact's own flags.
    checked(plan_ref);checked(admission_ref);checked(doc['scope']['vector']);validate_plan(plan)
    verify_sources(doc['verifierSources'])
    for ref in policies.values(): checked(ref)
    return {'schemaVersion':'acg.paired-research-verification.v1',
            'planSha256':plan_ref['sha256'],'admissionSha256':admission_ref['sha256'],
            'available':all(x['status']=='pass' for x in checks),'checks':checks,
            'scope':doc['scope'],'postRunRequired':['actual master/port consumption','actual placements and gaps','routed PG connectivity','route DRC, STA, IR and PPA'],
            'qualification':'Scoped research execution only; not universal placement, PVT or production reliability'}

def require_native(binding, report):
    exact(binding,('plan','admission') + tuple(k for k in ('physicalRegistry','characterizationRegistry','geometryRegistry','sitePdnRegistries','sitePdnSources') if k in binding),'native research binding')
    result = verify_admission(binding['admission'],binding['plan'],binding.get('physicalRegistry'),binding.get('characterizationRegistry'),binding.get('geometryRegistry'),binding.get('sitePdnRegistries'),binding.get('sitePdnSources'))
    if result['planSha256'] != report.get('planSha256') or report.get('branch') not in ('reference','treatment'):
        raise ValueError('native research plan/branch mismatch')
    plan=read_json(binding['plan']);selected=plan['branches'][report['branch']]
    for key in ('lef','liberty'):
        ref=report['inputs'][key]
        if any(ref.get(k)!=selected[key][k] for k in ('path','sha256')):
            raise ValueError('native selected input mismatch')
    doc=read_json(binding['admission'])
    for key,ref in doc['policies'].items():
        if any(report['inputs'][key].get(k)!=ref[k] for k in ('path','sha256')):
            raise ValueError('native policy mismatch')
    if not result['available']:
        raise ValueError('Research admission unavailable: '+'; '.join(x['branch']+'/'+x['capability']+':'+x['status'] for x in result['checks'] if x['status']!='pass'))
    return result

def main():
    p=argparse.ArgumentParser()
    for name in ('admission','admission-sha256','plan','plan-sha256'):p.add_argument('--'+name,required=True)
    p.add_argument('--physical-registry');p.add_argument('--physical-registry-sha256')
    p.add_argument('--characterization-registry');p.add_argument('--characterization-registry-sha256')
    p.add_argument('--geometry-registry');p.add_argument('--geometry-registry-sha256')
    for name in ('site-reference','site-treatment','site-scoped','site-geometry','site-common'):
        p.add_argument('--'+name);p.add_argument('--'+name+'-sha256')
    a=p.parse_args()
    try:
        if bool(a.physical_registry)!=bool(a.physical_registry_sha256):raise ValueError('complete platform registry reference required')
        registry={'path':a.physical_registry,'sha256':a.physical_registry_sha256} if a.physical_registry else None
        if bool(a.characterization_registry)!=bool(a.characterization_registry_sha256):raise ValueError('complete characterization registry reference required')
        char_registry={'path':a.characterization_registry,'sha256':a.characterization_registry_sha256} if a.characterization_registry else None
        if bool(a.geometry_registry)!=bool(a.geometry_registry_sha256):raise ValueError('complete geometry registry reference required')
        geo_registry={'path':a.geometry_registry,'sha256':a.geometry_registry_sha256} if a.geometry_registry else None
        site_refs={}
        for name in ('site_reference','site_treatment','site_scoped','site_geometry','site_common'):
            value=getattr(a,name); digest=getattr(a,name+'_sha256')
            if bool(value)!=bool(digest): raise ValueError('complete SITE/PG authority reference required')
            if value: site_refs[name]={'path':value,'sha256':digest}
        if site_refs and len(site_refs)!=5: raise ValueError('complete SITE/PG authority required')
        site_registries={'reference':site_refs['site_reference'],'treatment':site_refs['site_treatment']} if site_refs else None
        site_sources={k:site_refs['site_'+k] for k in ('scoped','geometry','common')} if site_refs else None
        result=verify_admission({'path':a.admission,'sha256':a.admission_sha256},{'path':a.plan,'sha256':a.plan_sha256},registry,char_registry,geo_registry,site_registries,site_sources)
    except (OSError,ValueError,KeyError,TypeError) as e:
        result={'schemaVersion':'acg.paired-research-verification.v1','available':False,'error':str(e)}
    print(json.dumps(result,allow_nan=False))
if __name__=='__main__': main()
