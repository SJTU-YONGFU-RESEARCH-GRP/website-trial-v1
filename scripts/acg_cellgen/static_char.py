#!/usr/bin/env python3
"""Zero-input constant (static tie) characterization producer.

Input schema ``acg.static-char.v1`` is the existing ``acg.char-bridge.v1``
request plus an explicit ``constant`` (0 or 1). The producer validates a real
no-input cell (exactly output/power/ground ports), a parasitic-RC extraction
binding, the frozen model closure, fixed 1.8 V / 25 C and exactly one static
replica, then measures settled supply leakage on two independent paths:

* reference: the scan-side static leakage kernel
  (``scripts/dtco/scan_libchar.py:power_tables`` with an exact one-replica
  static batch partition), reused through ``char_bridge.scan``;
* direct: the independent ``.meas`` static kernel
  (``scripts/acg_cellgen/char_bridge.py:direct_static``).

The symmetric 5 % rule is applied with no floor. The producer emits an
``acg.char-bridge-result.v1`` result (compatible with the server
``validateBridge`` contract), a constant Liberty per path (no input pins, no
timing arcs, ``cell_leakage_power``, ``pg_pin``, ``area``) and a static
characterization manifest. No LibCharX timing invocation is made: constant
cells have no arcs.

Reuses ``char_bridge.py`` kernels by import; it does not modify that module.
CLI: --input static.json --output fresh-directory [--timeout 450].
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import re
import signal
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRIDGE_PATH = HERE / 'char_bridge.py'
_spec = importlib.util.spec_from_file_location('acg_static_char_bridge', BRIDGE_PATH)
bridge = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)
scan = bridge.scan
_SCAN_PATH = Path(scan.__file__).resolve()
sys.path.insert(0, str(HERE.parent / 'ppa'))
from characterize import inspect_spice, statements  # noqa: E402

INPUT_SCHEMA = 'acg.static-char.v1'
RESULT_SCHEMA = 'acg.char-bridge-result.v1'
MANIFEST_SCHEMA = 'acg.static-char-manifest.v1'
SCOPE = ('Constant function and unloaded settled supply leakage at fixed TT, '
         'scan/LibCharX-side static leakage kernel vs independent .meas. No native LibCharX '
         'timing invocation (no arcs), no dynamic power/input capacitance/drive/reliability qualification.')
WINDOW_SECONDS = 1e-4
PLATEAU_STEP_SECONDS = 5e-8


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def static_only_batch_plan(dynamic, static, size=None):
    """Only one disconnected static replica; constants have no sensitized arcs."""
    require(list(dynamic) == [] and list(static) == ['s0'], 'exact one static constant replica required')
    require(size is None or (type(size) is int and size == 1), 'constant static batch size must be one')
    batches = [('power-static', ['s0'])]
    scan.validate_power_batches(['s0'], batches)
    return batches


def reference_leakage(config, cell, ports, source, wrapper, ngspice, work, timeout):
    original = scan.power_batch_plan
    try:
        scan.power_batch_plan = static_only_batch_plan
        return scan.power_tables(config, cell, [], ports, source, wrapper, ngspice, work, timeout)
    finally:
        scan.power_batch_plan = original


def validate(payload):
    """Fail closed on anything that is not a real no-input constant RC cell."""
    require(isinstance(payload, dict), 'static characterization request must be an object')
    require(payload.get('schemaVersion') == INPUT_SCHEMA, 'unsupported static characterization schema')
    for key in ('gds', 'extractedNetlist', 'extractionEvidence'):
        scan.frozen(payload[key])
    require(len({str(Path(payload[k]['path'])) for k in ('gds', 'extractedNetlist', 'extractionEvidence')}) == 3,
            'distinct extraction assets required')
    evidence = json.loads(Path(scan.frozen(payload['extractionEvidence'])).read_text())
    require(evidence.get('schemaVersion') == 'acg.extracted-spice.v1' and evidence.get('tool') == 'KLayout'
            and evidence.get('status') == 'PASS', 'device extraction has no successful KLayout attestation')
    require(payload.get('requiredExtractionScope', 'parasitic-rc') == 'parasitic-rc',
            'static characterization requires RC parasitic extraction')
    require(evidence.get('extractionScope') == 'parasitic-rc' and evidence.get('parasiticsIncluded') is True,
            'exact RC geometry binding required')
    require(evidence.get('gdsSha256') == payload['gds']['sha256']
            and evidence.get('extractedNetlistSha256') == payload['extractedNetlist']['sha256'],
            'extraction artifact hash binding differs')

    config = payload.get('scanLibcharConfig')
    require(isinstance(config, dict), 'missing scanLibcharConfig')
    require(config.get('spiceScale') == '1u' and evidence.get('spiceScale', config.get('spiceScale')) == '1u',
            'extraction and characterization geometry units differ')
    constant = payload.get('constant')
    require(type(constant) is int and constant in (0, 1), 'explicit constant 0 or 1 required')
    require(config.get('supplyVolts') == 1.8 and config.get('temperatureC') == 25,
            'fixed TT 1.8V/25C only')
    require(config.get('powerWindowSeconds') == WINDOW_SECONDS
            and config.get('powerPlateauTimeStepSeconds') == PLATEAU_STEP_SECONDS,
            'frozen 100us leakage window required')
    require(config.get('powerReplicaBatchSize') in (None, 1), 'exactly one static replica required')

    cells = config.get('cells')
    require(isinstance(cells, list) and len(cells) == 1, 'exactly one constant cell required')
    cell = cells[0]
    require(isinstance(cell, dict) and cell.get('inputs') == [], 'real no-input constant required')
    require(cell.get('function') == str(constant), 'cell function differs from explicit constant')
    require(cell.get('truthTable') == {'': constant}, 'truth table must be exactly {"": constant}')
    require(not cell.get('bodyPins'), 'constant cell has no body pins')
    for key in ('name', 'output', 'power', 'ground'):
        require(scan.valid_name(cell.get(key)), 'invalid constant cell pin/name')
    require(len({cell['name'], cell['output'], cell['power'], cell['ground']}) == 4,
            'unambiguous constant cell names required')
    require(cell.get('netlist') == payload.get('extractedNetlist'), 'same RC netlist required on both paths')

    models = [scan.frozen(item) for item in config['models']]
    require(models, 'frozen model closure required')
    entry = scan.frozen(config['modelEntry'])
    require(entry in models, 'model entry outside frozen closure')
    section = config.get('modelSection')
    require(section is None or scan.valid_name(section), 'invalid model section')
    common = Path(os.path.commonpath([str(path.parent) for path in models]))
    for model in models:
        inspect_spice(model, common, set(models))
    source = scan.frozen(cell['netlist'])
    inspect_spice(source, source.parent, set(models), True)

    lef = scan.frozen(config['lef'])
    scan.lef_area(lef.read_text(), cell['name'])
    if 'ngspiceStartup' in config:
        scan.frozen(config['ngspiceStartup'])
        require(config.get('ngspiceThreads') == 1, 'one pinned ngspice thread required')
    scan.ngspice_environment(config)

    for key in ('slewSeconds', 'loadFarads'):
        scan.number_array(config.get(key), key)
    scan.power_pretransition(config)
    scan.validate_load_definition(config)
    require(scan.positive(config.get('powerWindowSeconds')) and scan.positive(config.get('powerTimeStepSeconds')),
            'invalid sampling window')
    require(config['powerTimeStepSeconds'] <= min(config['slewSeconds']) / 20, 'direct timestep too coarse')
    require(config['powerWindowSeconds'] > 2 * max(config['slewSeconds']), 'direct window too short')
    plateau = config.get('powerPlateauTimeStepSeconds', config['powerTimeStepSeconds'])
    require(scan.positive(plateau) and config['powerTimeStepSeconds'] <= plateau <= config['powerWindowSeconds'] / 20
            and config['powerWindowSeconds'] / plateau <= 100000, 'invalid plateau sampling')

    headers = [line.split() for line in statements(source.read_text()) if line.lower().startswith('.subckt ')]
    headers = [header for header in headers if len(header) > 1 and header[1] == cell['name']]
    require(len(headers) == 1, 'extracted constant subcircuit missing or duplicated')
    ports = headers[0][2:]
    require(len(ports) == 3 and set(ports) == {cell['output'], cell['power'], cell['ground']},
            'exactly output/power/ground ports required')

    for item in [*config['models'], config['modelEntry'], config['lef']]:
        scan.frozen(item)
    return config, cell, ports, source, constant


def constant_liberty(config, cell, power):
    """Constant Liberty: no input pins, no timing/internal-power arcs, leakage + pg_pin + area."""
    require(bridge.finite(power) and power >= 0, 'invalid measured leakage')
    area = scan.lef_area(Path(scan.frozen(config['lef'])).read_text(), cell['name'])
    return '\n'.join([
        'library (research_constant_tt) {',
        ' time_unit : "1ns";',
        ' voltage_unit : "1V";',
        ' current_unit : "1mA";',
        ' capacitive_load_unit (1,pf);',
        ' leakage_power_unit : "1nW";',
        ' nom_voltage : %s;' % config['supplyVolts'],
        ' nom_temperature : %s;' % config['temperatureC'],
        ' cell (%s) {' % cell['name'],
        '  area : %.17g;' % area,
        '  cell_leakage_power : %.17g;' % (power * 1e9),
        '  leakage_power () { value : %.17g; }' % (power * 1e9),
        '  pg_pin (%s) { pg_type : primary_power; voltage_name : "VDD"; }' % cell['power'],
        '  pg_pin (%s) { pg_type : primary_ground; voltage_name : "VSS"; }' % cell['ground'],
        '  pin (%s) { direction : output; function : "%s"; related_power_pin : "%s"; related_ground_pin : "%s"; }'
        % (cell['output'], cell['function'], cell['power'], cell['ground']),
        ' }',
        '}',
        '',
    ])


def parse_constant_liberty(text, cell):
    """Read back a constant Liberty and reject any invented pin/arc or wrong constant."""
    cells = bridge.groups(text, 'cell')
    require(len(cells) == 1 and cells[0][0] == cell['name'], 'constant Liberty must contain exactly one cell')
    body = cells[0][1]
    pins = bridge.groups(body, 'pin')
    require(len(pins) == 1 and pins[0][0] == cell['output'], 'constant Liberty must have exactly one output pin')
    output = pins[0][1]
    require(bridge.attribute(output, 'direction') == 'output', 'constant output pin direction differs')
    require(bridge.attribute(output, 'function') == cell['function'], 'constant Liberty function differs')
    require(not bridge.groups(body, 'timing') and not bridge.groups(body, 'internal_power'),
            'constant Liberty must not contain timing/internal-power arcs')
    require(not bridge.groups(body, 'ff') and not bridge.groups(body, 'latch'), 'constant Liberty must not be sequential')
    states = bridge.groups(body, 'leakage_power')
    require(len(states) == 1, 'constant Liberty requires exactly one leakage_power state')
    leakage = float(bridge.attribute(states[0][1], 'value')) * 1e-9
    cell_leakage = float(bridge.attribute(body, 'cell_leakage_power')) * 1e-9
    require(bridge.finite(leakage) and leakage >= 0 and bridge.finite(cell_leakage)
            and math.isclose(leakage, cell_leakage, rel_tol=1e-12, abs_tol=0), 'inconsistent constant Liberty leakage')
    pg = dict(bridge.groups(body, 'pg_pin'))
    require(set(pg) == {cell['power'], cell['ground']}, 'constant Liberty must declare exactly power/ground pg_pin')
    require('primary_power' in pg[cell['power']] and 'primary_ground' in pg[cell['ground']],
            'constant Liberty pg_pin types differ')
    return {'leakageWatts': leakage, 'areaUm2': float(bridge.attribute(body, 'area'))}


def conditions_canonical_json(config, cell, constant):
    conditions = json.loads(bridge.conditions_canonical_json(config))
    conditions['constant'] = constant
    conditions['characterizationKind'] = 'static-tie'
    conditions['staticReplicaCount'] = 1
    conditions['timingArcCount'] = 0
    conditions['externalCapacitiveLoadFarads'] = 0
    return canonical_json(conditions)


def run(payload, output, timeout=450):
    out = Path(output).resolve()
    require(not out.exists(), 'static characterization output directory must be fresh')
    out.mkdir(parents=True)
    result = {'schemaVersion': RESULT_SCHEMA, 'accepted': False, 'code': 'TOOL_CRASH', 'scope': SCOPE,
              'artifacts': {},
              'kpi_snapshot': {'directMetrics': {}, 'libcharxMetrics': {},
                               'diagnosis': {'issues': [], 'mismatches': [],
                                             'relativeDifferenceDefinition': 'abs(a-b)/max(abs(a),abs(b)); zero/zero=0',
                                             'limit': 0.05, 'metricCount': 0, 'comparedMetrics': []}}}
    measurement_metadata = {}
    try:
        require(scan.positive(timeout), 'invalid timeout')
        config, cell, ports, source, constant = validate(payload)
        artifacts = result['artifacts']
        for key in ('gds', 'extractedNetlist', 'extractionEvidence'):
            artifacts[key] = dict(payload[key])
        artifacts.update({'extractionScope': 'parasitic-rc', 'parasiticsIncluded': True,
                          'bridgeScriptSha256': digest(__file__),
                          'scanLibcharScriptSha256': digest(_SCAN_PATH),
                          'charBridgeKernelSha256': digest(BRIDGE_PATH)})
        canonical = conditions_canonical_json(config, cell, constant)
        artifacts['characterizationConditionsCanonicalJson'] = canonical
        artifacts['conditionsSha256'] = hashlib.sha256(canonical.encode()).hexdigest()

        ng = Path(payload['ngspice']).resolve(strict=True)
        require(ng.is_file() and os.access(ng, os.X_OK), 'ngspice executable unavailable')
        initial = {str(path): digest(path) for path in (ng, Path(__file__), _SCAN_PATH, BRIDGE_PATH)}
        startup = scan.verify_ngspice_startup(config, ng, out / 'startup-preflight')
        if startup is not None:
            artifacts['ngspiceStartup'] = dict(config['ngspiceStartup'])
            observed = out / 'ngspice-startup.json'
            artifacts['ngspiceStartupObservation'] = {'path': str(observed), 'sha256': digest(observed)}

        wrapper = out / 'model.spice'
        entry = scan.frozen(config['modelEntry'])
        section = config.get('modelSection')
        wrapper.write_text('.param fnoicor=0 sw_stat_mismatch=0\n'
                           + ('.option scale=1u\n' if config.get('spiceScale') else '')
                           + ('.lib "%s" %s' % (entry, section) if section else '.include "%s"' % entry) + '\n')

        tables, leakage = reference_leakage(config, cell, ports, source, wrapper, ng, out / 'reference-static', timeout)
        require(tables == {} and set(leakage) == {''}, 'constant measurement inventory')
        reference = {bridge.metric_key(cell['name'], {'state': ''}, 'leakage'): leakage['']}
        direct = bridge.direct_static(config, cell, ports, source, wrapper, ng, out / 'direct-static', timeout)
        comparison = bridge.compare_metrics(direct, reference)

        reference_liberty = out / 'libcharx' / 'characterized.lib'
        direct_liberty = out / 'direct-characterized.lib'
        reference_liberty.parent.mkdir(parents=True, exist_ok=True)
        reference_liberty.write_text(constant_liberty(config, cell, leakage['']))
        direct_liberty.write_text(constant_liberty(config, cell, next(iter(direct.values()))))
        reference_readback = parse_constant_liberty(reference_liberty.read_text(), cell)
        direct_readback = parse_constant_liberty(direct_liberty.read_text(), cell)

        manifest = {
            'schemaVersion': MANIFEST_SCHEMA,
            'characterizationKind': 'static-tie',
            'method': ('No-input constant leakage: reference = scan-side static leakage kernel '
                       '(scripts/dtco/scan_libchar.py:power_tables with an exact one-replica static batch plan); '
                       'direct = independent .meas static kernel (scripts/acg_cellgen/char_bridge.py:direct_static).'),
            'noLibcharxTimingInvocation': True,
            'timingArcCount': 0,
            'inputPinCount': 0,
            'staticReplicaCount': 1,
            'cell': {'name': cell['name'], 'constant': constant, 'output': cell['output'],
                     'power': cell['power'], 'ground': cell['ground']},
            'conditions': {'voltage': config['supplyVolts'], 'temperatureC': config['temperatureC'],
                           'constant': constant, 'externalCapacitiveLoadFarads': 0, 'timingArcCount': 0},
            'measurementWindows': scan.power_measurement_windows(config),
            'referenceLeakageWatts': leakage[''],
            'directLeakageWatts': next(iter(direct.values())),
            'conditionsSha256': artifacts['conditionsSha256'],
            'sourceHashes': {'staticCharProducerSha256': artifacts['bridgeScriptSha256'],
                             'scanLibcharSha256': artifacts['scanLibcharScriptSha256'],
                             'charBridgeKernelSha256': artifacts['charBridgeKernelSha256']},
            'ngspiceSha256': digest(ng),
            'libertySha256': digest(reference_liberty),
        }
        manifest_path = out / 'libcharx' / 'manifest.json'
        manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + '\n')
        artifacts.update({
            'scanLibcharLiberty': {'path': str(reference_liberty), 'sha256': digest(reference_liberty)},
            'directPathLiberty': {'path': str(direct_liberty), 'sha256': digest(direct_liberty)},
            'scanLibcharManifest': {'path': str(manifest_path), 'sha256': digest(manifest_path)},
            'ngspice': {'path': str(ng), 'sha256': digest(ng)},
        })

        for path, expected in initial.items():
            require(digest(path) == expected, 'tool changed during characterization')
        for key in ('gds', 'extractedNetlist', 'extractionEvidence'):
            scan.frozen(payload[key])
        for item in [*config['models'], config['modelEntry'], config['lef'], cell['netlist']]:
            scan.frozen(item)
        if 'ngspiceStartup' in config:
            scan.frozen(config['ngspiceStartup'])

        result.update({key: comparison[key] for key in ('accepted', 'code')})
        result['kpi_snapshot'] = comparison['kpi_snapshot']
        result['conditions'] = {'voltage': config['supplyVolts'], 'temperatureC': config['temperatureC'],
                                'constant': constant,
                                'measurementWindows': scan.power_measurement_windows(config),
                                'externalCapacitiveLoadFarads': 0, 'timingArcCount': 0,
                                'measuredMetricCount': len(direct),
                                'libertyReadback': {'reference': reference_readback, 'direct': direct_readback}}
        result['inputCanonicalSha256'] = hashlib.sha256(canonical_json(payload).encode()).hexdigest()
        measurement_metadata = {'measurementWindows': scan.power_measurement_windows(config)}
    except Exception as error:
        result['accepted'] = False
        result['code'] = 'TOOL_CRASH'
        result['kpi_snapshot']['diagnosis']['issues'].append({'reason': str(error),
                                                              'exceptionType': type(error).__name__})
    snapshot = result['kpi_snapshot']
    snapshot.update(measurement_metadata)
    keys = set(snapshot['directMetrics']) | set(snapshot['libcharxMetrics']) \
        | set(snapshot['diagnosis'].get('comparedMetrics', []))
    for key, side in (('directMetrics', 'direct'), ('libcharxMetrics', 'libcharx')):
        snapshot[key], issues = bridge.sanitize_metrics(snapshot[key], side)
        if issues:
            snapshot['diagnosis']['issues'].extend(issues)
            result['accepted'] = False
            result['code'] = 'TOOL_CRASH'
    snapshot['diagnosis']['comparedMetrics'] = sorted(keys)
    snapshot['diagnosis']['metricCount'] = len(snapshot['diagnosis']['comparedMetrics'])
    (out / 'result.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--timeout', type=float, default=450)
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text())
    result = run(payload, args.output, args.timeout)
    print(json.dumps({'accepted': result['accepted'], 'code': result['code'],
                      'result': str(Path(args.output).resolve() / 'result.json')}))
    return 0 if result['accepted'] else 1


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, scan._terminate_worker)
    signal.signal(signal.SIGINT, scan._terminate_worker)
    sys.exit(main())
