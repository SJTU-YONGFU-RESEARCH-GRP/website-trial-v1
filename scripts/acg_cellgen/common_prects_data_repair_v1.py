"""Prospective common pre-CTS data repair; no timing/power admission.
Initial out-of-grid timing is search guidance. Final coordinates require audit.
"""
import copy
import hashlib
import json
import math
from pathlib import Path

SCHEMA = 'acg.common-prects-data-repair.v1'
POLICY = dict(schemaVersion=SCHEMA, maxTransitionNs=0.1, maxCapacitancePf=0.04,
    maxFanout=20, resizing='selected original masters only; audit actual replacements',
    insertedMasters='declared branch noninverting BUF only',
    originalInstances='preserve identity/master; no removal',
    fixedInstances='exact geometry/status/typed-PG preservation',
    legalization=['detailed_placement -use_diamond_legalizer -max_displacement {516 272}', 'check_placement -verbose'],
    clocks='ideal; repair_design excludes clock drivers; fresh CTS follows',
    routingResize=False, electricalLimitQualification=False,
    initialExtrapolation='search guidance only; final domain audit mandatory', publishPpa=False)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def ref(path):
    path = Path(path).resolve()
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def checked(item):
    if type(item) is not dict or set(item) != {'path', 'sha256'} or not Path(item['path']).is_absolute() or ref(item['path']) != item:
        raise ValueError('source hash/reference differs')
    return Path(item['path'])


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def coordinate_status(slew_ns, load_f, fanout, axes):
    if not finite(slew_ns) or not finite(load_f) or type(fanout) is not int or fanout < 0:
        return dict(status='UNAVAILABLE', reason='missing/null/nonfinite observation')
    if slew_ns <= 0 or load_f <= 0:
        return dict(status='UNAVAILABLE', reason='zero/static or nonpositive coordinate')
    lo_s, hi_s = axes['inputSlewNs']; lo_c, hi_c = axes['outputLoadF']
    if any(not finite(x) or x <= 0 for x in (lo_s, hi_s, lo_c, hi_c)) or lo_s > hi_s or lo_c > hi_c:
        raise ValueError('invalid measured axes')
    return dict(status='MODELED_COORDINATE_IN_DOMAIN' if lo_s <= slew_ns <= hi_s and lo_c <= load_f <= hi_c else 'MODELED_COORDINATE_OUTSIDE_DOMAIN',
        projectTargetViolations=dict(transition=slew_ns > POLICY['maxTransitionNs'],
            capacitance=load_f > POLICY['maxCapacitancePf'] * 1e-12, fanout=fanout > POLICY['maxFanout']),
        measuredAncestryProven=False)


def audit_topology(before, after, buffer_master, buffer_output, allowed):
    """Collapse only newly inserted BUF nets; compare original endpoint partitions.

    This first scope preserves original masters: selected libraries have one drive
    strength per function. repair_design can resize; an actual replacement is a
    retained failure, not permission for arbitrary functional/geometry changes.
    """
    bi, ai = before['instances'], after['instances']
    if not bi or not set(bi) <= set(ai):
        raise ValueError('original instance removed/empty inventory')
    for name, old in bi.items():
        new = ai[name]
        if new['master'] != old['master']:
            raise ValueError('original master resized/replaced outside scoped policy')
        if old['fixed'] and new != old:
            raise ValueError('fixed instance geometry/status/PG changed')
    extra = set(ai) - set(bi)
    if any(ai[n]['master'] != buffer_master or ai[n]['fixed'] for n in extra):
        raise ValueError('unselected inserted master/fixed buffer')
    if any(v['master'] not in allowed for v in ai.values() if not v['fixed']):
        raise ValueError('unselected movable master')
    bt, at = before['terminals'], after['terminals']
    if not set(bt) <= set(at):
        raise ValueError('original terminal removed')
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        # Iterative compression avoids recursion limits on long buffer chains.
        root = x
        while parent[root] != root: root = parent[root]
        while parent[x] != x:
            old = parent[x]; parent[x] = root; x = old
        return root
    def join(x, y):
        a, b = find(x), find(y)
        if a == b: raise ValueError('inserted buffer cycle/redundant parallel merge')
        parent[a] = b
    edges = []
    inserted = {}
    for key in set(at) - set(bt):
        if not key.startswith('I:') or '/' not in key:
            raise ValueError('unexpected added signal terminal')
        instance, pin = key[2:].rsplit('/', 1)
        inserted.setdefault(instance, set()).add(pin)
    if set(inserted) != extra:
        raise ValueError('inserted signal instance inventory differs')
    for name in sorted(extra):
        if inserted[name] != {'A', buffer_output}:
            raise ValueError('buffer signal pin inventory differs')
        a, b = (at[f'I:{name}/{pin}'] for pin in ('A', buffer_output))
        if a['direction'] != 'INPUT' or b['direction'] != 'OUTPUT' or a['net'] is None or b['net'] is None:
            raise ValueError('buffer direction/floating connection')
        join(a['net'], b['net']); edges.append((a['net'], b['net']))
    # An undirected partition alone would accept a buffer wired backwards.
    drivers = {}
    for key, term in at.items():
        is_driver = term['direction'] == ('INPUT' if key.startswith('B:') else 'OUTPUT')
        if is_driver and term['net'] is not None:
            drivers.setdefault(term['net'], []).append(key)
    for a, b in edges:
        if len(drivers.get(a, [])) != 1 or len(drivers.get(b, [])) != 1:
            raise ValueError('inserted buffer net has missing/multiple driver')
    old_groups, new_groups = {}, {}
    for key, old in bt.items():
        new = at[key]
        if {k:v for k,v in old.items() if k != 'net'} != {k:v for k,v in new.items() if k != 'net'}:
            raise ValueError('original terminal type changed')
        old_net = ('floating', key) if old['net'] is None else ('net', old['net'])
        new_net = ('floating', key) if new['net'] is None else ('net', find(new['net']))
        old_groups.setdefault(old_net, set()).add(key)
        new_groups.setdefault(new_net, set()).add(key)
    canonical = lambda groups: sorted(sorted(v) for v in groups.values())
    if canonical(old_groups) != canonical(new_groups):
        raise ValueError('original logical endpoint partition changed')
    anchored = {find(at[key]['net']) for key in bt if at[key]['net'] is not None}
    if any(find(a) not in anchored for a, _ in edges):
        raise ValueError('unanchored inserted buffer component')
    return dict(status='ORIGINAL_ENDPOINT_PARTITIONS_PRESERVED_THROUGH_SELECTED_BUFFERS',
        originalInstances=len(bi), insertedBuffers=len(extra),
        fixedInstances=sum(v['fixed'] for v in bi.values()),
        originalEndpointPartitionDigest=digest(canonical(old_groups)), eligibleForPpa=False)


def snapshot(block):
    instances, terminals = {}, {}
    for inst in block.getInsts():
        name = inst.getName(); box = inst.getBBox()
        if name in instances: raise ValueError('duplicate instance')
        pg = {}
        for pin in inst.getITerms():
            m = pin.getMTerm(); net = pin.getNet(); typ = str(m.getSigType())
            net_name = net.getName() if net else None
            if typ in ('POWER', 'GROUND'):
                pg[m.getName()] = dict(type=typ, net=net_name)
            else:
                terminals[f'I:{name}/{m.getName()}'] = dict(net=net_name, direction=str(m.getIoType()), type=typ)
        instances[name] = dict(master=inst.getMaster().getName(), fixed=bool(inst.isFixed()),
            bbox=[box.xMin(), box.yMin(), box.xMax(), box.yMax()], orient=str(inst.getOrient()),
            status=str(inst.getPlacementStatus()), pg=pg)
    for pin in block.getBTerms():
        net = pin.getNet()
        terminals['B:' + pin.getName()] = dict(net=net.getName() if net else None,
            direction=str(pin.getIoType()), type=str(pin.getSigType()))
    return dict(instances=instances, terminals=terminals)


def render_action(liberty_text, allowed):
    import common_eda_units_v1 as units
    from cts_checkpoint_v2 import candidate_whitelist_tcl
    return '\n'.join([candidate_whitelist_tcl(liberty_text, allowed),
        units.units_tcl('ACG_REPAIR_BEFORE'), units.rc_tcl('ACG_REPAIR_BEFORE'),
        'set_max_transition 0.1 [current_design]', 'set_max_capacitance 0.04 [current_design]',
        'set_max_fanout 20 [current_design]', 'estimate_parasitics -placement',
        'repair_design -verbose', *POLICY['legalization'], 'estimate_parasitics -placement',
        units.units_tcl('ACG_REPAIR_AFTER'), units.rc_tcl('ACG_REPAIR_AFTER'),
        'puts ACG_SCOPED_STRUCTURAL_REPAIR_COMPLETE']) + '\n'


def prepare_sources(replay_plan, replay_receipt):
    """Authenticate pre-CTS inputs now; missing measured model stays explicit."""
    import tap_replay_provenance_v5 as provenance
    plan = json.loads(checked(replay_plan).read_text()); branches = {}
    for name in ('reference', 'treatment'):
        proof = provenance.verify(replay_plan, replay_receipt, name)
        lineage = json.loads(checked(proof['lineage']).read_text())
        b = plan['branches'][name]
        branches[name] = dict(placedCheckpoint=lineage['placedCheckpoint'], lineage=proof['lineage'],
            reservation=lineage['reservation'], library=b['library'], lefs=b['lefs'],
            additionalLefs=b['additionalLefs'], roles=b['roles'], allowedMasters=b['allowedMasters'],
            manifest=b['manifest'], scopedReport=lineage['scopedReport'])
        checked(branches[name]['placedCheckpoint']); checked(branches[name]['reservation'])
    return dict(schemaVersion=SCHEMA, status='PREPARED_MISSING_MEASURED_DRIVE_MODEL',
        replayPlan=replay_plan, replayReceipt=replay_receipt, policy=copy.deepcopy(POLICY),
        policyDigest=digest(POLICY), branches=branches, setRC=plan['setRC'], observer=plan['observer'], openroad=plan['openroad'],
        commonPolicy=plan['commonPolicy'], source=ref(__file__), sourceEvidence=source_evidence(),
        requiredModel=dict(masters=['research_composed_dff_reset', 'research_composed_dff_set'],
            relatedPin='CLK', outputPin='Q', inputSlewThresholdPercent=[20,80],
            outputSlewThresholdPercent=[20,80], delayThresholdPercent=50,
            actualPairedGridRequired=True, setupHoldPowerRequiredForStructuralRepair=False),
        proposedBounds=dict(branchNativeSeconds=600, cleanupSecondsPerBranch=3, overallSeconds=1210,
            serialBranches=2, threads=1, noRetry=True),
        nativeAuthorized=False, eligibleForFlow=False, eligibleForPpa=False,
        limitations=['Initial high-fanout extrapolation guides search only.',
          'Final actual slew/load/fanout and ancestry must be reported; targets do not enforce coverage.',
          'Missing async-control cap is unavailable under actual constant-inactive proof.',
          'Fresh same-policy CTS follows repair; old CTS/PG cannot transfer.',
          'Local tool source explains behavior; installed binary build provenance is unavailable.'])


def source_evidence():
    root = Path('/home/duhaochen/OpenROAD-flow-scripts/tools/OpenROAD')
    return [ref(root / x) for x in ('src/rsz/src/Resizer.tcl', 'src/rsz/src/RepairDesign.cc', 'src/rsz/README.md', 'src/sta/sdc/Sdc.tcl')]

def validate_model(descriptor_ref, selected_library_ref, original_library_ref):
    """Bind writer output and exact consumed bodies; provenance approval is external."""
    from support_role_resolver import lib_groups
    from measured_characterization_v1 import references
    d = json.loads(checked(descriptor_ref).read_text())
    if d.get('status') != 'STRUCTURAL_DRIVE_DIAGNOSTIC_ONLY' or d.get('eligibleForFlow') is not False:
        raise ValueError('actual structural drive descriptor required')
    for item in references(d): checked(item)
    axes = d['axes']
    expected = dict(inputSlewPs=[12,250], outputLoadF=[3e-15,1e-13],
        inputSlewThresholdsPercent=[20,80], outputSlewThresholdsPercent=[20,80], delayThresholdPercent=50)
    if axes != expected:
        raise ValueError('measured drive axes/conventions differ')
    qualification = json.loads(checked(d['qualification']).read_text())
    if qualification.get('status') != 'INDEPENDENT_REFERENCE_5_PERCENT_PASS' or qualification.get('referenceDenominator') != 'absolute independent value' or qualification.get('v3ReplaySha256') != d['replay']['sha256']:
        raise ValueError('missing actual paired 5 percent qualification')
    original = checked(original_library_ref).read_text()
    selected = checked(selected_library_ref).read_text()
    model = checked(d['model']).read_text()
    old_cells, new_cells, model_cells = (lib_groups(s, 'cell') for s in (original, selected, model))
    targets = {'research_composed_dff_reset','research_composed_dff_set'}
    if set(model_cells) != targets or set(new_cells) != set(old_cells):
        raise ValueError('missing/extra consumed cell')
    for name in old_cells:
        if new_cells[name] != (model_cells[name] if name in targets else old_cells[name]):
            raise ValueError('consumed body differs from exact model/original: ' + name)
    for group in ('lu_table_template','power_lut_template'):
        old, new, add = (lib_groups(s,group) for s in (original, selected, model))
        expected_templates = dict(old)
        for name, body in add.items():
            if name in expected_templates and expected_templates[name] != body:
                raise ValueError('model template collision')
            expected_templates[name] = body
        if new != expected_templates:
            raise ValueError('consumed template inventory/body differs')
    # All consumed timing shares these conventions. No implicit 10-90 defaults.
    import re
    expected_thresholds = dict(input_threshold_pct_rise=50, input_threshold_pct_fall=50,
        output_threshold_pct_rise=50, output_threshold_pct_fall=50,
        slew_lower_threshold_pct_rise=20, slew_lower_threshold_pct_fall=20,
        slew_upper_threshold_pct_rise=80, slew_upper_threshold_pct_fall=80)
    for text in (original, selected, model):
        if re.findall(r'\btime_unit\s*:\s*"([^"]+)"\s*;',text) != ['1ns'] or len(re.findall(r'\bcapacitive_load_unit\s*\(\s*1(?:\.0*)?\s*,\s*pf\s*\)\s*;',text,re.I)) != 1:
            raise ValueError('model/consumed library time or capacitance units differ')
        for key, number in expected_thresholds.items():
            vals = re.findall(r'\b'+key+r'\s*:\s*([0-9.eE+-]+)\s*;',text)
            if len(vals) != 1 or not finite(float(vals[0])) or float(vals[0]) != number:
                raise ValueError('incompatible timing threshold convention')
    return dict(descriptor=descriptor_ref, library=selected_library_ref, axes=axes,
        sourceAuthentication='canonical qualification/process/source review remains external',
        eligibleForPpa=False)


def prepare_execution(prepared, descriptor_ref, treatment_library_ref, output):
    """Finish a fresh request when the actual measured/merged model exists."""
    import scoped_async_snapshot_v1 as snapshot_policy
    import scoped_async_runtime_v1 as scoped
    from cts_checkpoint_v2 import validate_roles, native_inventory
    actual = prepare_sources(prepared['replayPlan'], prepared['replayReceipt'])
    if actual != prepared: raise ValueError('prepared sources/policy changed')
    result = copy.deepcopy(prepared)
    result['modelBinding'] = validate_model(descriptor_ref, treatment_library_ref,
        prepared['branches']['treatment']['library'])
    result['branches']['treatment']['library'] = treatment_library_ref
    out = Path(output); out.mkdir(parents=True, exist_ok=False)
    for name,b in result['branches'].items():
        dest = out/name; dest.mkdir()
        original_manifest = copy.deepcopy(b['manifest'])
        original_manifest['closureAudit']['customLibertyFiles'] = [b['library']]
        original_manifest['selectedLibertySha256'] = b['library']['sha256']
        b['manifest'],b['snapshotRebind'] = snapshot_policy.execution_manifest(original_manifest,dest)
        b['scopedReport'] = scoped.validate(b['manifest'])
        library = checked(b['library']).read_text()
        validate_roles(library,b['roles'])
        # Authenticate selected signal pin dimensions/directions against exact LEFs.
        b['masterSpec'] = native_inventory(library,[checked(x).read_text() for x in b['lefs']],b['allowedMasters'])
    result.update(status='PREPARED_SCOPED_STRUCTURAL_REPAIR', sources=helper_sources())
    path = out/'request.json'; path.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return ref(path)


def helper_sources():
    import common_eda_units_v1 as units
    import cts_checkpoint_v2 as cts
    import tap_reservation_v2 as taps
    import checked_tcl_eval_v1 as tcl
    import scoped_async_snapshot_v1 as snapshot_policy
    import scoped_async_runtime_v1 as scoped
    import tap_scoped_activity_v1 as activity
    import physical_bringup_placement as placement
    # Bind relative local import closure too; a top-level hash alone omits helpers.
    import ast
    root = Path(__file__).resolve().parent
    pending = [Path(x.__file__) for x in (units,cts,taps,tcl,snapshot_policy,scoped,activity,placement)]
    pending += [root/'tap_replay_provenance_v5.py', root/'measured_characterization_v1.py', root/'support_role_resolver.py']
    found = set()
    while pending:
        path = pending.pop().resolve()
        if path in found: continue
        found.add(path)
        for node in ast.walk(ast.parse(path.read_text())):
            names = [x.name for x in node.names] if isinstance(node, ast.Import) else ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            for name in names:
                candidate = root/(name.split('.')[0]+'.py')
                if candidate.is_file() and candidate != Path(__file__).resolve(): pending.append(candidate)
    return [ref(x) for x in sorted(found)]


def recheck_execution(request):
    from measured_characterization_v1 import references
    if request.get('schemaVersion') != SCHEMA or request.get('status') != 'PREPARED_SCOPED_STRUCTURAL_REPAIR' or request.get('policy') != POLICY or request.get('policyDigest') != digest(POLICY) or request.get('source') != ref(__file__) or request.get('sources') != helper_sources():
        raise ValueError('request/source/policy differs')
    for item in references(request): checked(item)
    original = prepare_sources(request['replayPlan'],request['replayReceipt'])
    if set(request) != set(original) | {'modelBinding','sources'}:
        raise ValueError('request field inventory differs')
    for key in set(original)-{'status','branches'}:
        if original[key] != request[key]: raise ValueError('original common source/scope differs: '+key)
    model = request['modelBinding']
    if model != validate_model(model['descriptor'],model['library'],original['branches']['treatment']['library']):
        raise ValueError('model binding differs')
    import scoped_async_runtime_v1 as scoped
    from cts_checkpoint_v2 import validate_roles, native_inventory
    if set(request['branches']) != {'reference','treatment'}:
        raise ValueError('exact paired branch inventory required')
    for name,b in request['branches'].items():
        prior = original['branches'][name]
        if set(b) != set(prior) | {'snapshotRebind','masterSpec'}:
            raise ValueError('branch field inventory differs')
        for key in ('placedCheckpoint','lineage','reservation','lefs','additionalLefs','roles','allowedMasters'):
            if b[key] != prior[key]: raise ValueError('pre-CTS branch identity differs')
        if name == 'reference' and b['library'] != prior['library']:
            raise ValueError('reference library changed')
        if name == 'treatment' and b['library'] != model['library']:
            raise ValueError('treatment library differs')
        verify_manifest_binding(prior, b)
        scoped.recheck(b['manifest'],b['scopedReport'])
        library = checked(b['library']).read_text()
        validate_roles(library, b['roles'])
        if b['masterSpec'] != native_inventory(library,[checked(x).read_text() for x in b['lefs']],b['allowedMasters']):
            raise ValueError('native master dimensions/pins differ')
        if b['scopedReport']['selectedLiberty'] != b['library']:
            raise ValueError('activity linked library differs')
    return original


def verify_manifest_binding(prior, branch):
    import scoped_async_runtime_v1 as scoped
    import scoped_async_snapshot_v1 as snapshot_policy
    expected = copy.deepcopy(prior['manifest'])
    expected['closureAudit']['customLibertyFiles'] = [branch['library']]
    expected['selectedLibertySha256'] = branch['library']['sha256']
    original_ref = expected['activity']['policy']
    original = json.loads(checked(original_ref).read_text())
    targets = [ref(Path(scoped.__file__).resolve().parent/name) for name in scoped.HELPERS]
    derived = snapshot_policy.rebind_helpers(original, targets)
    proof = branch['snapshotRebind']
    semantic = copy.deepcopy(original); semantic.pop('helpers')
    wanted = dict(schemaVersion='acg.scoped-helper-snapshot-rebind.v1',
        originalPolicy=original_ref, executionPolicy=proof['executionPolicy'],
        semanticDigest=scoped.digest(semantic), sourceHelpers=original['helpers'],
        executionHelpers=targets, byteIdenticalHelpers=True, scientificPolicyUnchanged=True)
    if proof != wanted or json.loads(checked(proof['executionPolicy']).read_text()) != derived:
        raise ValueError('scope policy rebind differs')
    expected['activity']['policy'] = proof['executionPolicy']
    if expected != branch['manifest']:
        raise ValueError('derived manifest changed outside library/helper-path binding')


def render_restore(request, branch):
    import common_eda_units_v1 as units
    from cts_checkpoint_v2 import quote
    b = request['branches'][branch]
    return '\n'.join([units.normalize_tcl('ACG_COMMON_BEFORE_RC'),
        'read_sdc '+quote(checked(b['manifest']['renderedSdc'])),
        'source '+quote(checked(request['setRC'])),
        units.units_tcl('ACG_COMMON_AFTER_SOURCE'), units.rc_tcl('ACG_COMMON_AFTER_SOURCE'),
        'set_input_transition 0.1 [all_inputs]', 'set_clock_transition 0.1 [all_clocks]',
        'unset_propagated_clock [all_clocks]'])+'\n'


def native(request_ref, branch, output):
    """One fresh native repair; runtime is bounded by the external supervisor."""
    from openroad import Tech, Design
    import odb
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    import tap_scoped_activity_v1 as activity
    from physical_bringup_placement import geometry, audit_geometry
    request = json.loads(checked(request_ref).read_text())
    recheck_execution(request)
    if branch not in ('reference','treatment'): raise ValueError('unknown branch')
    b = request['branches'][branch]
    out = Path(output); out.mkdir(exist_ok=False)
    technology = Tech(); design = Design(technology)
    design.readDb(str(checked(b['placedCheckpoint'])))
    for item in b['additionalLefs']: technology.readLef(str(checked(item)))
    # Master association must precede Liberty read/dont-use classification.
    load = 'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library']))
    buffer = b['roles']['cts_buffer'][0]
    load += '\nset acg_buf [get_lib_cells '+cts.quote(buffer)+']\n'
    load += 'if {[llength $acg_buf]!=1 || ![get_property [lindex $acg_buf 0] is_buffer] || [get_property [lindex $acg_buf 0] dont_use]} {error "selected repair buffer unavailable"}\n'
    tcl.evaluate(design,load,out/'load-evaluation.json')
    tcl.evaluate(design,render_restore(request,branch),out/'restore-evaluation.json')
    block = design.getBlock()
    reservation = json.loads(checked(b['reservation']).read_text())
    spec = copy.deepcopy(b['masterSpec'])
    if reservation['plan'] is not None:
        m = reservation['actualTapMaster']
        spec[m['name']] = dict(sizeUm=[m['width']/reservation['dbu'],m['height']/reservation['dbu']],pins=sorted(m['pg']))
        taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'before-master-evaluation.json')
    before = snapshot(block)
    (out/'before.json').write_text(json.dumps(before,indent=2)+'\n')
    initial_geometry = audit_geometry(*geometry(block))
    action = render_action(checked(b['library']).read_text(),b['allowedMasters'])
    (out/'repair.tcl').write_text(action)
    tcl.evaluate(design,action,out/'repair-evaluation.json')
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'after-master-evaluation.json')
    after = snapshot(block)
    (out/'after.json').write_text(json.dumps(after,indent=2)+'\n')
    topology = audit_topology(before,after,buffer,b['roles']['cts_buffer'][1],set(b['allowedMasters']))
    actual_geometry = audit_geometry(*geometry(block))
    if reservation['plan'] is not None: taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,activity.hook(b['scopedReport'],reservation),out/'activity-evaluation.json')
    observe = 'set ::env(ACG_CTS_OBSERVATION) '+cts.quote(out/'pins.tsv')+'\nsource '+cts.quote(checked(request['observer']))
    tcl.evaluate(design,observe,out/'observer-evaluation.json')
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'final-units-evaluation.json')
    design.writeDb(str(out/'repaired.odb')); design.writeDef(str(out/'repaired.def'))
    tcl.evaluate(design,'write_verilog '+cts.quote(out/'repaired.v'),out/'verilog-evaluation.json')
    fresh = odb.dbDatabase.create(); odb.read_db(fresh,str(out/'repaired.odb'))
    reopened = fresh.getChip().getBlock()
    if snapshot(reopened) != after or audit_geometry(*geometry(reopened)) != actual_geometry:
        raise ValueError('serialized repair topology/placement differs')
    if reservation['plan'] is not None: taps.audit_reservation(reopened,reservation['plan'])
    for name in ('repaired.odb','repaired.def','repaired.v','pins.tsv'):
        if not (out/name).is_file() or not (out/name).stat().st_size:
            raise ValueError('missing native repair output: '+name)
    recheck_execution(request)
    result = dict(schemaVersion='acg.common-prects-data-repair-result.v1',
        status='SCOPED_STRUCTURAL_REPAIR',branch=branch,request=request_ref,
        sourceCheckpoint=b['placedCheckpoint'],policyDigest=request['policyDigest'],
        checkpoint=ref(out/'repaired.odb'),physicalDef=ref(out/'repaired.def'),
        mappedVerilog=ref(out/'repaired.v'),observation=ref(out/'pins.tsv'),
        before=ref(out/'before.json'),after=ref(out/'after.json'),topology=topology,
        initialGeometry=initial_geometry,finalGeometry=actual_geometry,
        actualModeledDomain='requires additive arc-coordinate and ancestry audit',
        eligibleForFlow=False,eligibleForPpa=False)
    (out/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',flush=True)
    return result



def assemble_model_library(original_library_ref, descriptor_ref, output):
    """Exact FF body replacement; preserve all other original Liberty bytes."""
    import re
    from support_role_resolver import lib_groups, NAME
    original = checked(original_library_ref).read_text()
    d = json.loads(checked(descriptor_ref).read_text())
    model = checked(d['model']).read_text()
    cells = lib_groups(model,'cell')
    targets = {'research_composed_dff_reset','research_composed_dff_set'}
    if set(cells) != targets: raise ValueError('exact two FF model bodies required')
    token = re.compile(r'"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\n]*|[{}]',re.M)
    def spans(text, kind):
        result = {}
        pattern = rf'(?m)^\s*{kind}\s*\(\s*"?({NAME})"?\s*\)\s*\{{'
        for match in re.finditer(pattern,text):
            depth = 1
            for mark in token.finditer(text,match.end()):
                if mark.group() == '{': depth += 1
                elif mark.group() == '}': depth -= 1
                if depth == 0: break
            else: raise ValueError('unterminated source group')
            name = match.group(1)
            if name in result: raise ValueError('duplicate source group')
            result[name] = (match.start(),mark.end())
        return result
    positions = spans(original,'cell')
    if not targets <= set(positions): raise ValueError('original FF bodies absent')
    selected = original
    for name,(start,end) in sorted(((n,positions[n]) for n in targets),key=lambda x:x[1][0],reverse=True):
        selected = selected[:start]+'\ncell ('+name+') {'+cells[name]+'}'+selected[end:]
    additions = ''
    for kind in ('lu_table_template','power_lut_template'):
        prior = lib_groups(original,kind)
        for name,body in lib_groups(model,kind).items():
            if name in prior and body != prior[name]: raise ValueError('model template collision')
            if name not in prior: additions += '\n'+kind+' ('+name+') {'+body+'}\n'
    first = min(a for a,b in spans(selected,'cell').values())
    selected = selected[:first]+additions+selected[first:]
    out = Path(output)
    with out.open('x') as stream: stream.write(selected)
    try: validate_model(descriptor_ref,ref(out),original_library_ref)
    except BaseException:
        # Preserve rejected derivative for diagnosis; caller must use fresh output.
        raise
    return ref(out)



def verify_lease(request_ref, lease_ref, output, affinity):
    lease = json.loads(checked(lease_ref).read_text())
    required = dict(schemaVersion='acg.scheduler.allocation.v1',
        task='common-prects-data-repair-v1',plan=request_ref,
        planSha256=request_ref['sha256'],output=str(Path(output).resolve()),
        threads=1,serialCalls=2,nativeSecondsPerCall=600,cleanupSecondsPerCall=3,
        wallSeconds=1210,maxSeconds=1210,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k) != v for k,v in required.items()):
        raise ValueError('scheduler task/plan/output/bounds differ')
    cpu = lease.get('cpu')
    if type(cpu) is not int or set(affinity) != {cpu}:
        raise ValueError('actual singleton affinity differs')
    return lease


def execute(request_ref, lease_ref, output):
    """Scheduler-owned diagnostic only; external 1210-second deadline required."""
    import os, time
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import scoped_async_runtime_v1 as scoped
    import tap_scoped_activity_v1 as activity
    started = time.monotonic()
    request = json.loads(checked(request_ref).read_text())
    verify_lease(request_ref,lease_ref,output,os.sched_getaffinity(0))
    recheck_execution(request)
    out = Path(output); out.mkdir(parents=True,exist_ok=False)
    result = dict(status='FAILED',request=request_ref,lease=lease_ref,branches={},
        scope='Pre-CTS structural data repair; no setup/hold, power, final CTS or route qualification',
        eligibleForFlow=False,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
            recheck_execution(request)
            remaining = 1207-(time.monotonic()-started)
            if remaining <= 3: raise TimeoutError('overall repair deadline exhausted')
            work = out/branch; log = out/(branch+'.log')
            entry = dict(status='FAILED',process={});result['branches'][branch]=entry
            argv = [request['openroad']['path'],'-no_init','-exit','-python',
                request['source']['path'],'native',request_ref['path'],request_ref['sha256'],branch,str(work)]
            cts.run_native(argv,log,min(600,remaining-3),entry['process'])
            text = log.read_text()
            actual = json.loads((work/'result.json').read_text())
            if actual.get('status') != 'SCOPED_STRUCTURAL_REPAIR' or actual.get('branch') != branch or actual.get('request') != request_ref or actual.get('policyDigest') != request['policyDigest'] or text.count('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED') != 1:
                raise ValueError('actual repair completion/identity differs')
            reserved = json.loads(checked(request['branches'][branch]['reservation']).read_text())
            entry.update(status='SCOPED_STRUCTURAL_REPAIR',result=ref(work/'result.json'),
                checkpoint=actual['checkpoint'],nativeLog=ref(log),
                commandUnitsReadback=units.verify(text),
                scopedReadback=scoped.readback(text,request['branches'][branch]['scopedReport']),
                reservedTapScopeReadback=activity.verify(text,reserved))
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],
            result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_SCOPED_STRUCTURAL_REPAIR'
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error)
        raise
    finally:
        try:
            checked(request_ref);checked(lease_ref);recheck_execution(request)
            result['inputsUnchanged']=True
        except BaseException as error:
            result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-started
        if result['elapsedSeconds'] > 1210:
            result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]
        (out/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status'] != 'PAIRED_SCOPED_STRUCTURAL_REPAIR':
        raise RuntimeError('repair final integrity/deadline check failed; see retained receipt')
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('action',choices=['native','execute','check'])
    parser.add_argument('request');parser.add_argument('request_sha')
    parser.add_argument('rest',nargs='*')
    args = parser.parse_args()
    item = dict(path=args.request,sha256=args.request_sha)
    if args.action == 'check':
        if args.rest: parser.error('check takes only request and SHA')
        recheck_execution(json.loads(checked(item).read_text()))
        print('READY_NO_NATIVE')
    elif args.action == 'native':
        if len(args.rest) != 2: parser.error('native requires branch and fresh output')
        native(item,*args.rest)
    else:
        if len(args.rest) != 3: parser.error('execute requires lease, lease SHA and fresh output')
        execute(item,dict(path=args.rest[0],sha256=args.rest[1]),args.rest[2])

