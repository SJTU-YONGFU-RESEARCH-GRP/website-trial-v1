"""Read-only replay of existing combinational dual-characterization artifacts.

A platform-pinned registry supplies expected conditions, geometry and producer
identities. This parser does not authenticate raw simulator measurements or
admit a flow; physical/context/domain and native-consumption gates are separate.
"""
import hashlib
import json
import math
import re
from pathlib import Path
from research_admission import checked
from support_role_resolver import lib_groups
import char_bridge as bridge


def same_metrics(actual, recorded):
    if type(recorded) is not dict or set(actual) != set(recorded):
        raise ValueError('complete expected metric inventory differs')
    for key, value in actual.items():
        other = recorded[key]
        if type(other) not in (int, float) or not math.isfinite(other):
            raise ValueError('nonfinite recorded measurement')
        # Serialization arithmetic only; scientific comparison remains 5%.
        if not math.isclose(value, other, rel_tol=2e-10, abs_tol=0):
            raise ValueError('retained Liberty differs from measurement: ' + key)


def references(value):
    if type(value) is dict:
        if set(value) == {'path', 'sha256'}:
            yield value
        else:
            for item in value.values(): yield from references(item)
    elif type(value) is list:
        for item in value: yield from references(item)


def verify_bridge(result_ref, selected_liberty_ref, expected, selected_lef_ref=None, static_verifier=None):
    """Replay a trusted, exact-cell record without trusting its PASS boolean."""
    keys = {'conditions', 'gds', 'extractedNetlist', 'producerSources'}
    if type(expected) is not dict or set(expected) != keys:
        raise ValueError('explicit registry expectation required')
    result = json.loads(checked(result_ref).read_text())
    if result.get('schemaVersion') != 'acg.char-bridge-result.v1':
        raise ValueError('unsupported measured-characterization producer')
    if result.get('accepted') is not True or result.get('code') != 'PASS':
        raise ValueError('original characterization did not complete successfully')
    diagnosis = result['kpi_snapshot']['diagnosis']
    if diagnosis.get('issues') or diagnosis.get('mismatches'):
        raise ValueError('original characterization retains errors')
    artifacts = result['artifacts']
    refs = [result_ref, selected_liberty_ref, *references(artifacts)]
    for ref in refs: checked(ref)
    for key in ('gds', 'extractedNetlist'):
        checked(expected[key])
        if artifacts.get(key) != expected[key]:
            raise ValueError('measured geometry/PEX identity differs: ' + key)
    sources = expected['producerSources']
    if type(sources) is not dict or set(sources) != {'bridge', 'scanLibchar'}:
        raise ValueError('both producer source bindings required')
    for key, field in (('bridge', 'bridgeScriptSha256'), ('scanLibchar', 'scanLibcharScriptSha256')):
        checked(sources[key]); refs.append(sources[key])
        if artifacts.get(field) != sources[key]['sha256']:
            raise ValueError('measured producer source identity differs')
    raw = artifacts['characterizationConditionsCanonicalJson']
    if hashlib.sha256(raw.encode()).hexdigest() != artifacts.get('conditionsSha256'):
        raise ValueError('characterization conditions digest differs')
    config = json.loads(raw)
    if config != expected['conditions']:
        raise ValueError('characterization scientific conditions differ')
    if artifacts.get('extractionScope') != 'parasitic-rc' or artifacts.get('parasiticsIncluded') is not True:
        raise ValueError('actual distributed RC characterization required')
    if static_verifier is not None:
        cell, = config['cells']
        proof = static_verifier(result_ref, selected_liberty_ref, cell['name'])
        for ref in refs: checked(ref)
        return proof
    check_library_context(checked(artifacts['directPathLiberty']).read_text(),
                          checked(artifacts['scanLibcharLiberty']).read_text())
    direct = bridge.reference_metrics(checked(artifacts['directPathLiberty']), config)
    reference = bridge.reference_metrics(checked(artifacts['scanLibcharLiberty']), config)
    same_metrics(direct, result['kpi_snapshot']['directMetrics'])
    same_metrics(reference, result['kpi_snapshot']['libcharxMetrics'])
    comparison = bridge.compare_metrics(direct, reference)
    if not comparison['accepted']:
        raise ValueError('actual two-path comparison exceeds fixed 5% or is incomplete')
    selected_text = checked(selected_liberty_ref).read_text()
    measured_text = checked(artifacts['scanLibcharLiberty']).read_text()
    check_library_context(selected_text, measured_text)
    selected = lib_groups(selected_text, 'cell')
    measured = lib_groups(measured_text, 'cell')
    # Exact bodies preserve signed values, tables and all limits. Only outer
    # library packaging can differ; never transplant scalars by cell name.
    annotations = {}
    for name, body in measured.items():
        if selected.get(name) == body:
            continue
        if selected_lef_ref is None or name not in selected:
            raise ValueError('selected Liberty cell differs from measured cell: ' + name)
        from m02_bind_measured_supplies import annotated_body
        from support_role_resolver import lef_blocks
        macro = lef_blocks(checked(selected_lef_ref).read_text(), 'MACRO').get(name)
        if macro is None:
            raise ValueError('selected LEF lacks measured master: ' + name)
        annotated, function, devices = annotated_body(body, name, macro, checked(expected['extractedNetlist']).read_text())
        if selected[name] != annotated:
            raise ValueError('selected Liberty differs beyond verified supply annotations: ' + name)
        refs.append(selected_lef_ref)
        annotations[name] = dict(function=function, transistors=devices, selectedLef=selected_lef_ref)
    for ref in refs: checked(ref)
    for key in ('gds', 'extractedNetlist'): checked(expected[key])
    relative = lambda a,b: abs(a-b)/max(abs(a),abs(b)) if a or b else 0.0
    return {'schemaVersion': 'acg.measured-characterization-replay.v1',
            'masters': sorted(measured), 'metricCount': len(reference),
            'maxRelativeDifference': max(relative(direct[k], reference[k]) for k in reference),
            'conditions': config, 'result': result_ref,
            'selectedLiberty': selected_liberty_ref,
            'gds': expected['gds'], 'extractedNetlist': expected['extractedNetlist'],
            'producerSources': sources, 'eligibleForFlow': False, 'supplyAnnotations': annotations,
            'scope': 'Declared measured domain only; no downstream range or physical/site qualification',
            'rawMeasurementAuthentication': 'External platform-pinned producer/artifact registry required'}


def diagnostic_policy(variables, common):
    """Common first-CTS operation; no publication or repair fallback."""
    if (type(common) is not dict or common.get('publishPpa') is not False
            or type(common.get('tieSeparationUm')) is not int):
        raise ValueError('strict diagnostic policy types required')
    if common != {'schemaVersion': 'acg.diagnostic-cts-policy.v1',
                  'stopAfter': 'cts', 'publishPpa': False,
                  'antenna': 'disabled-by-frozen-flow',
                  'tieRepair': 'per-load', 'tieSeparationUm': 0,
                  'externalTap': 'skipped-before-cts-diagnostic-only'}:
        raise ValueError('explicit isolated common CTS policy required')
    required = {key: '1' for key in ('SKIP_ANTENNA_REPAIR',
        'SKIP_ANTENNA_REPAIR_PRE_GRT', 'SKIP_ANTENNA_REPAIR_POST_DRT')}
    required.update(SKIP_REPAIR_TIE_FANOUT='0', TIE_SEPARATION='0', TAPCELL_TCL='')
    if any(variables.get(key) != value for key,value in required.items()):
        raise ValueError('frozen common antenna/tie policy differs')
    return {'policy': common, 'requiredVariables': required,
            'postFloorplanRequired': ['every actual tie driver uses selected role master/port',
                'each repaired constant net has one load; exceptions remain unavailable'],
            'postCtsRequired': ['actual selected support consumption and native domain report'],
            'eligibleForPpa': False, 'eligibleForFlow': False}


def check_library_context(selected, measured):
    """Cell-body equality cannot protect changed units or table templates."""
    prefix = lambda text: re.split(r'\bcell\s*\(', text, maxsplit=1)[0]
    for name, value in {'time_unit':'1ns', 'voltage_unit':'1V',
                        'current_unit':'1mA', 'leakage_power_unit':'1nW'}.items():
        if bridge.attribute(prefix(measured), name) != value:
            raise ValueError('unsupported measured Liberty unit: ' + name)
    for name in ('delay_model', 'time_unit', 'voltage_unit', 'current_unit',
                 'leakage_power_unit', 'nom_voltage', 'nom_temperature',
                 'input_threshold_pct_rise', 'input_threshold_pct_fall',
                 'output_threshold_pct_rise', 'output_threshold_pct_fall',
                 'slew_lower_threshold_pct_rise', 'slew_lower_threshold_pct_fall',
                 'slew_upper_threshold_pct_rise', 'slew_upper_threshold_pct_fall'):
        if bridge.attribute(prefix(selected), name) != bridge.attribute(prefix(measured), name):
            raise ValueError('selected library context differs: ' + name)
    cap = lambda text: re.findall(r'\bcapacitive_load_unit\s*\(\s*([^)]*)\)', prefix(text))
    if len(cap(measured)) != 1 or cap(selected) != cap(measured):
        raise ValueError('selected library capacitance units differ')
    for kind in ('lu_table_template', 'power_lut_template'):
        actual = lib_groups(selected, kind)
        for name, body in lib_groups(measured, kind).items():
            if actual.get(name) != body:
                raise ValueError('selected library template differs: ' + name)
