#!/usr/bin/env python3
"""Declared sequential (DFF_RESET / DFF_SET) characterization producer.

The research DFF source is a declared equivalent transformation of the SKY130
official ``dfrtp_1``/``dfstp_2`` source: the platform has no LibCharX sequential
flow, so this producer authenticates the existing REAL sequential measurements
(setup/hold/clk-to-Q searches, directed functional control, async recovery/removal,
reset pulse bracket), and uses the one new real measurement prepared for the new
extracted source (static leakage), then assembles:

* the scoped diagnostic Liberty for the new master (ff state, real setup/hold,
  real clk-to-Q, real measured static leakage), and
* the declared result document ``acg.dff-char-result.v1`` plus a manifest binding
  every produced byte to the hash-authenticated measurement inputs.

Every measurement value comes from a hash-bound real evidence artifact; a missing,
ambiguous, or inconsistent record fails closed. This is explicitly a DECLARED
diagnostic assembly: no new timing measurement, qualification, Ibex or signoff.

CLI: ``dff_producer.py --input request.json --output NEW_DIR``
"""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

REQUEST_SCHEMA = 'acg.dff-producer-request.v1'
RESULT_SCHEMA = 'acg.dff-char-result.v1'
MANIFEST_SCHEMA = 'acg.dff-producer-manifest.v1'
LEAKAGE_SCHEMA = 'acg.dff-leakage-evidence.v1'
TIMING_SCHEMA = 'acg.sequential-diagnostic.v1'
CROSSCHECK_SCHEMA = 'acg.sequential-libchar-crosscheck.v1'
FUNCTIONAL_SCHEMA = 'acg.directed-sequential.evidence.v1'
ASYNC_SCHEMA = 'acg.async-api-diagnostic.v1'
PULSE_SCHEMA = 'acg.reset-pulse-diagnostic.v1'
TIMING_CONDITIONS = {
    'vddV': 1.8, 'temperatureC': 25, 'fullRampSeconds': 2e-11, 'loadFarads': 8.716644520785195e-15,
    'stepSeconds': 2e-12, 'thresholdV': 0.9, 'logicLowMaxV': 0.54, 'logicHighMinV': 1.26,
    'maxClockToQDegradation': 0.1, 'cpuPolicy': 'one thread requested through private startup',
}
LIMITATIONS = [
    'Declared assembly of real prior sequential measurements; no new timing measurement run.',
    'Timing records are measured on the official source; the new master is a declared equivalent layout/network transformation.',
    'Static leakage is measured on the declared extracted new source.',
    'Scoped diagnostic Liberty only; setup/hold/pulse records carry their recorded bracket/censoring policies.',
    'This characterization is for the self-designed 9T fallback DFF source, not the official SkyWater dfrtp_1 generated cell; the official 28T cell has no generated GDS.',
    'Declared diagnostic characterization only; not qualification, not Ibex, not PPA, not foundry signoff.',
]
LEAKAGE_STATE_KEYS = {'q', 'd', 'clk', 'leakageWatts', 'sampleLeakageWatts', 'sampleOutputVolts'}


def sha(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path):
    path = str(Path(path).resolve())
    return {'path': path, 'sha256': sha(path)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def verify(value):
    if isinstance(value, dict):
        if set(value) == {'path', 'sha256'}:
            path = Path(value['path'])
            require(isinstance(value['sha256'], str) and re.fullmatch(r'[0-9a-f]{64}', value['sha256']) is not None,
                    'invalid reference hash')
            require(path.is_absolute() and path.is_file(), 'missing referenced file: %s' % path)
            require(sha(path) == value['sha256'], 'referenced file differs: %s' % path)
            return
        for item in value.values():
            verify(item)
    elif isinstance(value, list):
        for item in value:
            verify(item)


def load_json(value, label):
    require(isinstance(value, dict) and set(value) == {'path', 'sha256'}, 'invalid %s reference' % label)
    return json.loads(Path(value['path']).read_text())


def lef_area(lef_text, master):
    macro = re.search(r'\bMACRO\s+' + re.escape(master) + r'\s+(.*?)\bEND\s+' + re.escape(master) + r'(?:\s|$)', lef_text, re.S)
    require(macro is not None, 'master absent from the LEF')
    size = re.search(r'\bSIZE\s+([0-9.eE+-]+)\s+BY\s+([0-9.eE+-]+)\s*;', macro.group(1))
    require(size is not None, 'LEF SIZE absent')
    area = float(size.group(1)) * float(size.group(2))
    require(finite(area) and area > 0, 'invalid LEF area')
    return area


def netlist_ports(netlist, subckt):
    lines = Path(netlist).read_text().splitlines()
    headers = [line for line in lines if re.match(r'^\s*\.subckt\s', line, re.I)]
    selected = [line for line in headers if line.split()[1] == subckt]
    require(len(selected) == 1, 'netlist must contain exactly one matching subckt')
    tokens = selected[0].split()
    require(not any('=' in token for token in tokens[2:]), 'unsupported subckt port declaration')
    return tokens[2:]


def check_async_stimulus(request, timing, ports):
    """Authenticate each source timing deck and check the actual DUT control connection."""
    control = request['asyncControl']
    pin = control['pin']
    active = 0 if control['activeLevel'] == 'low' else request['conditions']['vddV']
    inactive = request['conditions']['vddV'] - active
    folder = Path(timing['simulationNetlist']['path']).parent
    for index, trial in enumerate(timing['trials']):
        require(trial['trial'] == index, 'timing trial sequence differs')
        deck = folder / ('trial-%d.cir' % index)
        require(sha(deck) == trial['deckSha256'], 'timing trial deck digest differs')
        text = deck.read_text()
        instances = re.findall(r'^Xdut[ \t]+(.+)$', text, re.M | re.I)
        require(len(instances) == 1 and instances[0].split() == [*ports, request['cellName']],
                'timing trial DUT pin order differs')
        drives = re.findall(r'^V\S+[ \t]+' + re.escape(pin) + r'[ \t]+0[ \t]+PWL\(([^)]+)\)',
                            text, re.M | re.I)
        require(len(drives) == 1, 'timing trial %d does not drive asynchronous pin %s' % (index, pin))
        points = [float(v) for v in drives[0].split()]
        require(len(points) == 8 and points[::2] == [0, 2.9e-10, 3.1e-10, 4e-9]
                and points[1::2] == [active, active, inactive, inactive],
                'timing trial does not assert then release the asynchronous pin')


def validate(request, request_path):
    require(isinstance(request, dict), 'request must be an object')
    require(request.get('schemaVersion') == REQUEST_SCHEMA, 'unsupported DFF producer request schema')
    require(request.get('function') in ('DFF_RESET', 'DFF_SET'), 'unsupported DFF function')
    require(request.get('kind') == 'declared-sequential-characterization', 'invalid DFF declaration kind')
    cell = request.get('cellName')
    master = request.get('master')
    require(isinstance(cell, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', cell) is not None, 'invalid cell name')
    require(isinstance(master, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', master) is not None, 'invalid master')
    verify(request)
    pins = request.get('pins')
    require(isinstance(pins, dict) and set(pins) == {'D', 'CLK', 'Q', 'VDD', 'VSS', 'async'}, 'invalid DFF pin map')
    async_control = request.get('asyncControl')
    require(isinstance(async_control, dict) and set(async_control) == {'pin', 'kind', 'activeLevel'}, 'invalid async control')
    require(async_control['kind'] == ('reset' if request['function'] == 'DFF_RESET' else 'set'), 'async control kind differs')
    require(async_control['activeLevel'] in ('low', 'high'), 'invalid async active level')
    require(pins['async'] == async_control['pin'], 'async control pin differs from the pin map')
    require(len(pins.values()) == len(set(pins.values())), 'duplicate DFF pin')
    conditions = request.get('conditions')
    require(isinstance(conditions, dict) and set(conditions) == {'vddV', 'temperatureC', 'corner'}, 'invalid DFF conditions')
    require(conditions['corner'] == 'tt' and conditions['vddV'] == 1.8 and conditions['temperatureC'] == 25,
            'fixed TT 1.8V/25C only')
    new_ports = netlist_ports(request['netlist']['path'], cell)
    require(set(new_ports) == set(pins.values()), 'netlist ports differ from the declared pin map')
    require(len(new_ports) == len(set(new_ports)), 'duplicate netlist port')
    extracted_ports = netlist_ports(request['extractedNetlist']['path'], cell)
    require(set(extracted_ports) == set(new_ports), 'extracted netlist ports differ from the source netlist')

    timing = load_json(request['timingEvidence'], 'timing evidence')
    require(timing.get('schemaVersion') == TIMING_SCHEMA, 'unsupported timing evidence schema')
    require(timing.get('conditions') == TIMING_CONDITIONS, 'timing evidence conditions differ')
    searches = timing.get('searches')
    require(isinstance(searches, dict) and set(searches) == {'setup_rise', 'setup_fall', 'hold_rise', 'hold_fall'},
            'incomplete setup/hold search set')
    for name, record in searches.items():
        require(isinstance(record, dict) and {'baselineClockToQSeconds', 'failOffsetSeconds', 'passOffsetSeconds',
                                              'repeatTrials', 'directedTrials'} <= set(record),
                'incomplete %s search record' % name)
        for key in ('baselineClockToQSeconds', 'failOffsetSeconds', 'passOffsetSeconds'):
            require(finite(record[key]), 'nonfinite %s %s' % (name, key))
        require(record['failOffsetSeconds'] < record['passOffsetSeconds'], 'invalid %s bracket order' % name)
    require(isinstance(timing.get('trials'), list) and len(timing['trials']) >= 64, 'incomplete real trial inventory')
    require(any(trial.get('pass') is False for trial in timing['trials']) and
            any(trial.get('pass') is True for trial in timing['trials']), 'timing evidence has no pass/fail bracketing')
    require(all(isinstance(timing.get(key), str) and re.fullmatch(r'[0-9a-f]{64}', timing[key]) is not None for key in
                ('writerSha256', 'ngspiceSha256', 'privateSpinitSha256', 'requestSha256')),
            'timing evidence lacks writer/runtime provenance')

    timing_source = request.get('timingSource', 'official-source-declared-transfer')
    require(timing_source in ('official-source-declared-transfer', 'measured-on-source'), 'invalid timing source')
    if timing_source == 'measured-on-source':
        require(timing.get('timingSource') == 'measured-on-source' and
                timing.get('sourceNetlistSha256') == request['netlist']['sha256'],
                'timing evidence was not measured on the declared DFF source')
        check_async_stimulus(request, timing, new_ports)
        directions = {'setup_rise': 'rise', 'setup_fall': 'fall', 'hold_rise': 'fall', 'hold_fall': 'rise'}
        crosscheck = None
    else:
        require(isinstance(request.get('crosscheckEvidence'), dict), 'crosscheck evidence required for declared-transfer timing')
        crosscheck = load_json(request['crosscheckEvidence'], 'crosscheck evidence')
        require(crosscheck.get('schemaVersion') == CROSSCHECK_SCHEMA, 'unsupported crosscheck evidence schema')
        require(crosscheck.get('directEvidenceSha256') == request['timingEvidence']['sha256'],
                'crosscheck evidence is not bound to the timing evidence')
        results = crosscheck.get('results')
        require(isinstance(results, dict) and set(results) == set(searches), 'crosscheck result set differs')
        directions = {}
        for name in searches:
            item = results[name]
            require(isinstance(item, dict) and item.get('dataDirection') in ('rise', 'fall'),
                    'crosscheck %s lacks a data direction' % name)
            direct = item.get('direct')
            require(isinstance(direct, dict), 'crosscheck %s lacks direct records' % name)
            for key in ('baselineClockToQSeconds', 'failOffsetSeconds', 'passOffsetSeconds'):
                require(direct.get(key) == searches[name][key], 'crosscheck %s %s differs from timing evidence' % (name, key))
            directions[name] = item['dataDirection']
        require(set(directions.values()) == {'rise', 'fall'}, 'crosscheck data directions are not complete')

    functional = load_json(request['functionalEvidence'], 'functional evidence')
    official_master = request.get('officialMaster')
    require(isinstance(official_master, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', official_master) is not None,
            'invalid official master')
    if functional.get('schemaVersion') == 'acg.m02-dff-official-functional.v1':
        # New-source directed functional validation produced for the declared DFF transformation.
        require(functional.get('status') == 'PASS' and functional.get('positiveCasesPass') is True and
                functional.get('negativeControlsCaught') is True and functional.get('crossCaseConsistencyPass') is True,
                'official-source functional validation did not pass')
        results_by_case = functional.get('results')
        require(isinstance(results_by_case, dict), 'official-source functional results missing')
        converted = results_by_case.get('converted')
        original_case = results_by_case.get('original')
        require(isinstance(converted, dict) and converted.get('kind') == 'positive' and converted.get('pass') is True and
                converted.get('allSamplesPass') is True and isinstance(converted.get('samples'), list) and converted['samples'],
                'converted functional case did not pass')
        require(isinstance(original_case, dict) and original_case.get('pass') is True, 'original functional control did not pass')
        functional_record = {
            'schemaVersion': 'acg.m02-dff-official-functional.v1',
            'status': functional['status'],
            'originalSamples': len(original_case.get('samples') or []),
            'convertedSamples': len(converted.get('samples') or []),
            'crossCaseMaxSampleDifferenceV': (functional.get('crossCaseConsistency') or {}).get('original_vs_converted', {}).get('maxSampleDifferenceV'),
            'negativeControlsCaught': functional['negativeControlsCaught'],
        }
    elif functional.get('schemaVersion') == 'acg.m02-dff-fallback-functional.v1':
        require(functional.get('status') == 'PASS' and functional.get('cell') == cell and
                functional.get('positiveCasesPass') is True and functional.get('negativeControlsCaught') is True,
                'fallback DFF functional validation did not pass')
        positive = (functional.get('functional') or {}).get('positive')
        samples = positive.get('samples') if isinstance(positive, dict) else None
        require(isinstance(samples, list) and samples and all(isinstance(s, dict) and s.get('pass') is True for s in samples),
                'fallback functional positive samples missing or failing')
        functional_record = {
            'schemaVersion': 'acg.m02-dff-fallback-functional.v1', 'status': functional['status'],
            'cell': functional['cell'], 'sampleCount': len(samples),
            'negativeControlsCaught': functional['negativeControlsCaught'],
        }
    else:
        require(functional.get('schemaVersion') == FUNCTIONAL_SCHEMA, 'unsupported functional evidence schema')
        require(isinstance(request.get('officialNetlist'), dict), 'official netlist reference required for official functional evidence')
        require(functional.get('voltageV') == 1.8 and functional.get('temperatureC') == 25, 'functional evidence PVT differs')
        controls = [item for item in functional.get('results', [])
                    if item.get('case') == official_master and item.get('kind') == 'official positive control']
        require(len(controls) == 1, 'functional evidence lacks the official positive control')
        control = controls[0]
        require(control.get('exitCode') == 0 and isinstance(control.get('samples'), list) and control['samples'] and
                all(isinstance(sample, dict) and sample.get('pass') is True for sample in control['samples']),
                'official functional control did not pass')
        functional_record = {'schemaVersion': FUNCTIONAL_SCHEMA, 'officialControl': control['case'],
                             'sampleCount': len(control['samples'])}

    async_results = None
    if request.get('asyncEvidence'):
        async_evidence = load_json(request['asyncEvidence'], 'async evidence')
        require(async_evidence.get('schemaVersion') == ASYNC_SCHEMA, 'unsupported async evidence schema')
        async_results = async_evidence.get('results')
        require(isinstance(async_results, dict) and set(async_results) == {'recovery', 'removal', 'clock_high', 'clock_low'},
                'incomplete async constraint inventory')
        for name, record in async_results.items():
            require(isinstance(record, dict) and record.get('status') == 'bracketed' and
                    finite(record.get('passSeconds')) and finite(record.get('failSeconds')),
                    'async %s is not bracketed' % name)

    pulse = None
    pulse_results = None
    if request.get('pulseEvidence'):
        pulse = load_json(request['pulseEvidence'], 'pulse evidence')
        require(pulse.get('schemaVersion') == PULSE_SCHEMA, 'unsupported pulse evidence schema')
        pulse_results = pulse.get('results')
        require(isinstance(pulse_results, dict) and pulse_results.get('status') == 'bracketed' and
                finite(pulse_results.get('passSeconds')) and finite(pulse_results.get('failSeconds')),
                'reset pulse evidence is not bracketed')

    leakage = load_json(request['leakageEvidence'], 'leakage evidence')
    require(leakage.get('schemaVersion') == LEAKAGE_SCHEMA, 'unsupported leakage evidence schema')
    require(leakage.get('cellName') == cell and leakage.get('conditions') == conditions, 'leakage evidence identity differs')
    require(leakage.get('netlist') == request['extractedNetlist'], 'leakage evidence netlist differs')
    require(leakage.get('modelEntry') == request['modelEntry'], 'leakage evidence model entry differs')
    require(leakage.get('models') == request['models'], 'leakage evidence model closure differs')
    states = leakage.get('states')
    require(isinstance(states, list) and len(states) == 4, 'incomplete leakage state inventory')
    coverage = set()
    for item in states:
        require(isinstance(item, dict) and set(item) == LEAKAGE_STATE_KEYS, 'invalid leakage state record')
        key = (item['q'], item['d'], item['clk'])
        require(all(value in (0, 1) for value in key) and key not in coverage, 'invalid leakage state')
        coverage.add(key)
        require(item['clk'] == 0, 'declared leakage states require CLK low')
        require(finite(item['leakageWatts']) and item['leakageWatts'] >= 0, 'invalid measured leakage')
        require(isinstance(item['sampleLeakageWatts'], list) and len(item['sampleLeakageWatts']) == 3 and
                all(finite(value) for value in item['sampleLeakageWatts']), 'invalid leakage samples')
        require(isinstance(item['sampleOutputVolts'], list) and len(item['sampleOutputVolts']) == 3,
                'invalid leakage output samples')
    require(coverage == {(q, d, 0) for q in (0, 1) for d in (0, 1)}, 'leakage state coverage differs')
    require(isinstance(leakage.get('ngspice'), dict) and isinstance(leakage.get('ngspice', {}).get('sha256'), str),
            'leakage evidence lacks the ngspice provenance')
    require(isinstance(leakage.get('limitations'), list) and leakage['limitations'], 'leakage evidence lacks limitations')

    release = None
    if 'releaseEvidence' in request:
        from m02_dff_release_constraints import constraints
        release = constraints(request)
    area = lef_area(Path(request['lef']['path']).read_text(), master)
    if request.get('officialNetlist'):
        netlist_ports(request['officialNetlist']['path'], official_master)
    return {
        'cell': cell, 'master': master, 'function': request['function'],
        'pins': pins, 'asyncControl': async_control, 'conditions': conditions,
        'area': area, 'timing': timing, 'searches': searches, 'directions': directions,
        'crosscheck': crosscheck, 'timingSource': timing_source,
        'functional': functional, 'functionalRecord': functional_record,
        'release': release, 'asyncResults': async_results, 'pulse': pulse, 'pulseResults': pulse_results,
        'leakage': leakage, 'states': states, 'requestPath': str(Path(request_path).resolve()),
    }


def legacy_liberty(context):
    pins = context['pins']
    master = context['master']
    control = context['asyncControl']
    searches = context['searches']
    directions = context['directions']
    async_results = context['asyncResults']
    pulse = context['pulseResults']
    control_expression = ('!' if control['activeLevel'] == 'low' else '') + pins['async']
    attr = 'clear' if control['kind'] == 'reset' else 'preset'

    def f(value):
        require(finite(value), 'nonfinite Liberty value')
        return format(value, '.17g')

    setup_rise = searches['setup_rise']['passOffsetSeconds']
    setup_fall = searches['setup_fall']['passOffsetSeconds']
    hold_by_direction = {directions[name]: searches[name]['passOffsetSeconds'] for name in ('hold_rise', 'hold_fall')}
    rise = searches['setup_rise']['baselineClockToQSeconds']
    fall = searches['setup_fall']['baselineClockToQSeconds']
    max_leakage = max(state['leakageWatts'] for state in context['states'])
    lines = [
        '/* DIAGNOSTIC ONLY: declared sequential characterization; no new timing run, no signoff. */',
        'library (acg_dff_declared) {',
        '  technology : cmos;', '  delay_model : table_lookup;',
        '  time_unit : "1ns";', '  voltage_unit : "1V";', '  current_unit : "1mA";',
        '  leakage_power_unit : "1nW";', '  capacitive_load_unit (1, pf);',
        '  input_threshold_pct_rise : 50;', '  input_threshold_pct_fall : 50;',
        '  output_threshold_pct_rise : 50;', '  output_threshold_pct_fall : 50;',
        '  slew_lower_threshold_pct_rise : 20;', '  slew_lower_threshold_pct_fall : 20;',
        '  slew_upper_threshold_pct_rise : 80;', '  slew_upper_threshold_pct_fall : 80;',
        '  nom_voltage : 1.8;', '  nom_temperature : 25;',
        '  cell (%s) {' % master,
        '    area : %s;' % f(context['area']),
        '    ff (IQ, IQN) {',
        '      next_state : "%s";' % pins['D'],
        '      clocked_on : "%s";' % pins['CLK'],
        '      %s : "%s";' % (attr, control_expression),
        '    }',
        '    cell_leakage_power : %s;' % f(max_leakage * 1e9),
    ]
    for state in context['states']:
        terms = ['%s%s' % ('' if state['q'] else '!', pins['Q']),
                 '%s%s' % ('' if state['d'] else '!', pins['D']),
                 '%s%s' % ('' if state['clk'] else '!', pins['CLK']),
                 '%s%s' % ('' if control['activeLevel'] == 'low' else '!', pins['async'])]
        lines += ['    leakage_power () {', '      when : "%s";' % ' & '.join(terms),
                  '      value : %s;' % f(state['leakageWatts'] * 1e9), '    }']
    lines += ['    pin (%s) { direction : input; }' % pins['D'],
              '    pin (%s) { direction : input; }' % pins['CLK'],
              '    pin (%s) { direction : input; }' % pins['async']]
    lines += ['    pin (%s) { direction : output; function : "IQ"; related_power_pin : "%s"; related_ground_pin : "%s"; }'
              % (pins['Q'], pins['VDD'], pins['VSS'])]
    lines += ['    pg_pin (%s) { pg_type : primary_power; voltage_name : "%s"; }' % (pins['VDD'], pins['VDD']),
              '    pg_pin (%s) { pg_type : primary_ground; voltage_name : "%s"; }' % (pins['VSS'], pins['VSS'])]
    lines += ['    timing () {', '      related_pin : "%s";' % pins['CLK'],
              '      timing_type : rising_edge;', '      timing_sense : positive_unate;',
              '      cell_rise (scalar) {', '        values ("%s");' % f(rise), '      }',
              '      cell_fall (scalar) {', '        values ("%s");' % f(fall), '      }', '    }']
    lines += ['    timing () {', '      related_pin : "%s";' % pins['CLK'],
              '      timing_type : setup_rising;',
              '      rise_constraint (scalar) {', '        values ("%s");' % f(setup_rise), '      }',
              '      fall_constraint (scalar) {', '        values ("%s");' % f(setup_fall), '      }', '    }']
    lines += ['    timing () {', '      related_pin : "%s";' % pins['CLK'],
              '      timing_type : hold_rising;',
              '      rise_constraint (scalar) {', '        values ("%s");' % f(hold_by_direction['rise']), '      }',
              '      fall_constraint (scalar) {', '        values ("%s");' % f(hold_by_direction['fall']), '      }', '    }']
    if async_results:
        lines += ['    timing () {', '      related_pin : "%s";' % pins['async'],
                  '      timing_type : recovery_rising;',
                  '      rise_constraint (scalar) {', '        values ("%s");' % f(async_results['recovery']['passSeconds']), '      }', '    }',
                  '    timing () {', '      related_pin : "%s";' % pins['async'],
                  '      timing_type : removal_rising;',
                  '      rise_constraint (scalar) {', '        values ("%s");' % f(async_results['removal']['passSeconds']), '      }', '    }']
    if pulse:
        lines += ['    timing () {', '      related_pin : "%s";' % pins['async'],
                  '      timing_type : min_pulse_width_low;',
                  '      fall_constraint (scalar) {', '        values ("%s");' % f(pulse['passSeconds']), '      }', '    }']
    lines += ['  }', '}', '']
    return '\n'.join(lines)


def table(name, seconds):
    return f'        {name} (scalar) {{ values ("{seconds * 1e9:.17g}"); }}'


def arc(clock, kind, first, second):
    return '\n'.join(['      timing () {', f'        related_pin : "{clock}";',
                      f'        timing_type : {kind};', first, second, '      }'])


def crossings(rows, column, threshold, rising):
    points = []
    for a, b in zip(rows, rows[1:]):
        lo, hi = a[column], b[column]
        if (lo < threshold <= hi) if rising else (lo > threshold >= hi):
            points.append(a[0] + (b[0] - a[0]) * (threshold - lo) / (hi - lo))
    return points


def output_slew(payload, direction, delay):
    evidence = Path(payload['timingEvidence']['path'])
    timing = json.loads(evidence.read_text())
    cases = [r for r in timing['trials'] if r['kind'] == 'setup' and r['pass']
             and r['limitSeconds'] is None and r['outputDirection'] == direction
             and r['clockToQSeconds'] == delay]
    if len(cases) != 1:
        raise ValueError('missing unique measured baseline waveform')
    case = cases[0]
    stem = evidence.parent / f'trial-{case["trial"]}'
    wave, deck = stem.with_suffix('.trace'), stem.with_suffix('.cir')
    wave_ref = ref(str(wave.resolve()))
    pins = payload['pins']
    if (wave_ref['sha256'] != case['traceSha256'] or ref(str(deck))['sha256'] != case['deckSha256']
            or f'wrdata {wave.name} v({pins["Q"]}) v({pins["CLK"]}) v({pins["D"]})' not in deck.read_text()):
        raise ValueError('waveform or signal order differs')
    rows = [list(map(float,line.split())) for line in wave.read_text().splitlines()]
    if (not rows or any(len(r) != 4 or not all(map(math.isfinite, r)) for r in rows)
            or any(a[0] >= b[0] for a,b in zip(rows,rows[1:]))):
        raise ValueError('invalid waveform grid')
    vdd = timing['conditions']['vddV']
    clock = crossings(rows, 2, vdd * 0.5, True)[-1]
    edge = direction == 'rise'
    thresholds = (0.2, 0.5, 0.8) if edge else (0.8, 0.5, 0.2)
    times = [[t for t in crossings(rows, 1, vdd * pct, edge) if t > clock] for pct in thresholds]
    if any(len(ts) != 1 for ts in times):
        raise ValueError('ambiguous post-clock output transition')
    a,m,b = [ts[0] for ts in times]
    if not a < m < b or abs(m-clock-delay) > timing['conditions']['stepSeconds']:
        raise ValueError('waveform does not reproduce declared clock-to-Q')
    return b-a, dict(direction=direction, seconds=b-a, waveform=wave_ref, clockToQSeconds=m-clock)


def measured_liberty(context, payload):
    text = legacy_liberty(context)
    pins = context['pins']
    searches = context['searches']
    parts = [text[:text.index('    pin (')].rstrip(), f'    pin ({pins["D"]}) {{ direction : input;']
    for kind in ('setup','hold'):
        by_edge = {context['directions'][k]: r['passOffsetSeconds'] for k,r in searches.items() if k.startswith(kind+'_')}
        parts.append(arc(pins['CLK'],kind+'_rising',table('rise_constraint',by_edge['rise']),
                         table('fall_constraint',by_edge['fall'])))
    parts.extend(['    }', f'    pin ({pins["CLK"]}) {{ direction : input; clock : true; }}',
                  f'    pin ({pins["async"]}) {{ direction : input;'])
    if context.get('release'):
        for kind,seconds in context['release']['passSeconds'].items():
            parts.extend(['      timing () {',f'        related_pin : "{pins["CLK"]}";',
                          f'        timing_type : {kind}_rising;',table('rise_constraint',seconds),'      }'])
        parts.append('    }')
    else:
        parts[-1] += ' }'
    parts.extend([f'    pin ({pins["Q"]}) {{ direction : output; function : "IQ";',
                  f'      related_power_pin : "{pins["VDD"]}"; related_ground_pin : "{pins["VSS"]}";'])
    records = []
    edge = ['      timing () {', f'        related_pin : "{pins["CLK"]}";', '        timing_type : rising_edge;']
    for direction in ('rise','fall'):
        delay = searches['setup_'+direction]['baselineClockToQSeconds']
        duration, record = output_slew(payload,direction,delay)
        edge.append(table('cell_'+direction,delay))
        records.append(record)
    for record in records:
        edge.append(table(record['direction']+'_transition',record['seconds']))
    parts.extend([*edge,'      }','    }',text[text.index('    pg_pin ('):text.index('    timing ()')].rstrip(),'  }','}',''])
    return '\n'.join(parts), records


def liberty(context):
    if context['timingSource'] == 'measured-on-source' and not context['asyncResults'] and not context['pulseResults']:
        payload = json.loads(Path(context['requestPath']).read_text())
        return measured_liberty(context,payload)[0]
    return legacy_liberty(context)


def run(request_path, output):
    out = Path(output).resolve()
    require(not out.exists(), 'output directory must not exist')
    payload = json.loads(Path(request_path).read_text())
    context = validate(payload, request_path)
    out.mkdir(parents=True)
    liberty_text = liberty(context)
    (out / 'candidate.lib').write_text(liberty_text)
    liberty_ref = ref(str(out / 'candidate.lib'))
    producer_ref = ref(str(Path(__file__).resolve()))
    request_ref = {'path': str(Path(request_path).resolve()), 'sha256': sha(request_path)}
    limitations = LIMITATIONS
    if context['release']:
        limitations = ['Declared diagnostic Liberty at the selected process, supply, temperature, slew and load; full library qualification pending.',
                       'Setup/hold measured on source. Recovery/removal derived from selected extracted waveforms.',
                       'Static leakage scope and sampling follow the bound leakage evidence.']
    result = {
        'schemaVersion': RESULT_SCHEMA,
        'declared': True,
        'accepted': True,
        'code': 'PASS',
        'kind': 'declared-sequential-characterization',
        'cellName': context['cell'],
        'master': context['master'],
        'function': context['function'],
        'charCategory': 'sequential',
        'clockEdge': 'rising',
        'pins': {'D': context['pins']['D'], 'CLK': context['pins']['CLK'],
                 'Q': context['pins']['Q'], 'VDD': context['pins']['VDD'], 'VSS': context['pins']['VSS'],
                 'async': context['pins']['async']},
        'asyncControl': context['asyncControl'],
        'conditions': context['conditions'],
        **({'sourceProvenance': payload['sourceProvenance']} if payload.get('sourceProvenance') else {}),
        'producer': producer_ref,
        'request': request_ref,
        'measurement': {
            'schemaVersion': 'acg.dff-measurement-records.v1',
            'officialMaster': payload['officialMaster'],
            'timing': {
                'evidence': payload['timingEvidence'],
                'schemaVersion': TIMING_SCHEMA,
                'setupHold': {name: {key: context['searches'][name][key] for key in
                                     ('baselineClockToQSeconds', 'failOffsetSeconds', 'passOffsetSeconds')}
                              for name in sorted(context['searches'])},
                'dataDirection': context['directions'],
                'trialCount': len(context['timing']['trials']),
                'writerSha256': context['timing']['writerSha256'],
                'ngspiceSha256': context['timing']['ngspiceSha256'],
                'privateSpinitSha256': context['timing']['privateSpinitSha256'],
                'requestSha256': context['timing']['requestSha256'],
                'conditions': context['timing']['conditions'],
            },
            'crosscheck': ({'evidence': payload['crosscheckEvidence'], 'schemaVersion': CROSSCHECK_SCHEMA,
                            'criterion': context['crosscheck'].get('criterion')} if context['crosscheck'] else None),
            **({'extractedRelease':context['release']} if context['release'] else {}),
            'timingSource': context['timingSource'],
            'functional': {'evidence': payload['functionalEvidence'], **context['functionalRecord']},
            'async': ({'evidence': payload['asyncEvidence'], 'schemaVersion': ASYNC_SCHEMA,
                       'results': context['asyncResults']} if context['asyncResults'] else None),
            'pulse': ({'evidence': payload['pulseEvidence'], 'schemaVersion': PULSE_SCHEMA,
                       'results': context['pulseResults'], 'criterion': context['pulse'].get('criterion'),
                       'widthDefinition': context['pulse'].get('widthDefinition')} if context['pulse'] else None),
            'leakage': {'evidence': payload['leakageEvidence'], 'schemaVersion': LEAKAGE_SCHEMA,
                        'states': context['states'],
                        'cellLeakagePowerWatts': max(s['leakageWatts'] for s in context['states']),
                        'policy': 'cell_leakage_power = maximum of the eight measured quiet states (conservative declared policy)',
                        'ngspice': context['leakage']['ngspice'], 'method': context['leakage']['method']},
        },
        'liberty': liberty_ref,
        'records': 4 + (2 if context['release'] else 0) + (4 if context['asyncResults'] else 0) + (1 if context['pulse'] else 0) + 4,
        'limitations': limitations + ([] if context['asyncResults'] or context['release'] else ['Async recovery/removal constraints were not measured on this source.']) + ([] if context['pulse'] else ['Async reset minimum pulse width was not measured on this source.']),
    }
    (out / 'result.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    manifest = {
        'schemaVersion': MANIFEST_SCHEMA,
        'cellName': context['cell'],
        'master': context['master'],
        'function': context['function'],
        'charCategory': 'sequential',
        'declared': True,
        'producer': producer_ref,
        'inputRequest': request_ref,
        'measurementSources': {key: payload[key] for key in (
            'timingEvidence', 'crosscheckEvidence', 'functionalEvidence', 'asyncEvidence', 'pulseEvidence',
            'releaseEvidence', 'leakageEvidence') if key in payload and payload[key] is not None},
        'physicalSources': {key: payload[key] for key in (
            'netlist', 'gds', 'lef', 'lefEvidence', 'pvSummary', 'extractedNetlist', 'extractionEvidence')},
        'officialSources': {'officialMaster': payload['officialMaster'], **({'officialNetlist': payload['officialNetlist']} if payload.get('officialNetlist') else {})},
        **({'sourceProvenance': payload['sourceProvenance']} if payload.get('sourceProvenance') else {}),
        'outputs': {'result': ref(str(out / 'result.json')), 'liberty': liberty_ref},
        'recordCount': result['records'],
        'limitations': limitations,
    }
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'DFF_PRODUCER_READY', 'cellName': context['cell'],
                      'records': result['records'], 'libertySha256': liberty_ref['sha256'],
                      'manifest': ref(str(out / 'manifest.json'))}, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    run(args.input, args.output)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:  # noqa: BLE001 - CLI fails closed with one line
        print(json.dumps({'status': 'FAILED', 'error': repr(error)}))
        sys.exit(1)
