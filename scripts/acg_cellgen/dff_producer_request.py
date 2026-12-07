#!/usr/bin/env python3
"""Request builder and real leakage-evidence measurer for the declared DFF producer.

The DFF class has no LibCharX flow and the new official-DFF research source is a
declared equivalent transformation of the SKY130 ``dfrtp_1``/``dfstp_2`` source, so
its characterization is *declared*: real existing sequential measurements are
authenticated and assembled, and the only new measurement is the static leakage of
the new extracted source. This module provides the three deterministic steps used to
prepare ``acg.dff-producer-request.v1``:

  build     -- author the request document from explicit real-source references
  measure   -- run real ngspice transient leakage on the request's extracted netlist
  finalize  -- attach the measured leakage evidence reference to the request

No number is invented: every metric in the request/evidence comes from a hash-bound
real artifact, and a missing/ambiguous record makes the step fail closed.

CLI examples:
  dff_producer_request.py build   --sources sources.json --output request.base.json
  dff_producer_request.py measure --request request.base.json --output leakage-evidence.json
  dff_producer_request.py finalize --request request.base.json --leakage leakage-evidence.json --output request.json
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REQUEST_SCHEMA = 'acg.dff-producer-request.v1'
LEAKAGE_SCHEMA = 'acg.dff-leakage-evidence.v1'
NGSPICE = '/usr/local/bin/ngspice'
WINDOW_SECONDS = 1e-4
SAMPLES = (7.0e-5, 8.0e-5, 9.0e-5)
SETTLE_FINE_SECONDS = 4.2e-8
RAMP_SECONDS = 1e-9
RESET_START_SECONDS = 0.0
RESET_RELEASE_SECONDS = 2.0e-8
CAPTURE_EDGE_SECONDS = 3.0e-8
FINAL_START_SECONDS = 4.0e-8
STOP_SECONDS = 1.1e-4
STEP_SECONDS = 2e-7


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


def verify(value):
    """Authenticate every ``{path, sha256}`` reference recursively; fail closed."""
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


SOURCE_KEYS = {
    'schemaVersion', 'cellName', 'function', 'master', 'kind', 'pins', 'asyncControl', 'conditions',
    'officialMaster', 'netlist', 'gds', 'lef', 'lefEvidence', 'pvSummary', 'extractedNetlist',
    'extractionEvidence', 'models', 'modelEntry', 'modelSection', 'ngspice',
    'timingEvidence', 'officialNetlist', 'crosscheckEvidence', 'functionalEvidence', 'asyncEvidence',
    'pulseEvidence', 'leakageEvidence',
}
SOURCE_BASE_KEYS = (SOURCE_KEYS - {'leakageEvidence'}) | {'timingSource', 'spinit', 'sourceProvenance'}
SOURCE_REQUIRED_KEYS = SOURCE_BASE_KEYS - {'timingEvidence', 'crosscheckEvidence', 'asyncEvidence', 'pulseEvidence', 'timingSource', 'spinit', 'officialNetlist', 'sourceProvenance'}
SOURCE_OPTIONAL_KEYS = {'timingEvidence', 'crosscheckEvidence', 'asyncEvidence', 'pulseEvidence', 'timingSource', 'spinit', 'sourceProvenance'}


def build(sources, output):
    """Author the base request from explicit real-source references."""
    require(isinstance(sources, dict) and SOURCE_REQUIRED_KEYS <= set(sources) and set(sources) <= SOURCE_BASE_KEYS,
            'invalid DFF sources key set')
    if 'timingSource' in sources:
        require(sources['timingSource'] in ('official-source-declared-transfer', 'measured-on-source'), 'invalid timing source')
    require(sources['schemaVersion'] == REQUEST_SCHEMA, 'unsupported DFF producer request schema')
    require(sources['function'] in ('DFF_RESET', 'DFF_SET'), 'unsupported DFF function')
    require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', sources['cellName']) is not None, 'invalid DFF cell name')
    require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*', sources['master']) is not None, 'invalid DFF master')
    require(sources['kind'] == 'declared-sequential-characterization', 'invalid DFF declaration kind')
    require(not Path(output).exists(), 'fresh request output file required')
    verify(sources)
    Path(output).write_text(json.dumps(sources, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'DFF_REQUEST_READY', 'request': ref(output)}, sort_keys=True))


def _netlist_ports(netlist, cell):
    text = Path(netlist).read_text()
    headers = [line for line in text.splitlines() if re.match(r'^\s*\.subckt\s', line, re.I)]
    selected = [line for line in headers if line.split()[1] == cell]
    require(len(selected) == 1, 'netlist must contain exactly one matching subckt')
    tokens = selected[0].split()
    ports = tokens[2:]
    require(len(ports) == len(set(ports)) and len(ports) >= 5, 'invalid netlist port list')
    require(not any('=' in token for token in ports), 'unsupported subckt port declaration')
    return ports


def _wrapper(models, model_entry, model_section):
    entry = Path(model_entry).resolve()
    require(entry.is_file() and any(Path(model['path']).resolve() == entry for model in models),
            'model entry outside the frozen closure')
    if model_section is None:
        return '.param fnoicor=0 sw_stat_mismatch=0\n.option scale=1u\n.include "%s"\n' % (entry,)
    require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', model_section) is not None, 'invalid model section')
    return '.param fnoicor=0 sw_stat_mismatch=0\n.option scale=1u\n.lib "%s" %s\n' % (entry, model_section)


def _deck(request, output_dir):
    netlist = Path(request['extractedNetlist']['path'])
    cell = request['cellName']
    ports = _netlist_ports(netlist, cell)
    pins = request['pins']
    require(set(pins.values()) == set(ports), 'request pin map differs from the extracted netlist ports')
    vdd = request['conditions']['vddV']
    control = request['asyncControl']['pin']
    active_low = request['asyncControl']['activeLevel'] == 'low'
    states = []
    # Four measured quiet states (Q x D with CLK low); the async control is held inactive.
    for q in (0, 1):
        for data in (0, 1):
            states.append({'q': q, 'd': data, 'clk': 0})
    lines = ['ACG declared DFF static leakage',
             '.options method=gear maxord=2',
             '.include "%s"' % output_dir.joinpath('model.spice').resolve(),
             '.include "%s"' % output_dir.joinpath('simulation.sp').resolve(),
             '.temp %.17g' % request['conditions']['temperatureC']]
    for index, state in enumerate(states):
        prefix = 's%d' % index
        nodes = {name: '%s_%s' % (prefix, name) for name in ports}
        require('VDD' in nodes and 'VSS' in nodes and 'Q' in nodes, 'netlist lacks VDD/VSS/Q nodes')
        lines.append('V%s_vdd %s 0 %.17g' % (prefix, nodes['VDD'], vdd))
        lines.append('V%s_vss %s 0 0' % (prefix, nodes['VSS']))

        def pwl(points):
            return 'PWL(' + ' '.join('%0.17g %0.17g' % (time, value) for time, value in points) + ')'

        # Reset is asserted from t=0, released before the capture edge; the capture
        # edge stores the requested Q state, then the final D/CLK state is held.
        reset_points = [(0.0, 0.0 if active_low else vdd),
                        (RESET_RELEASE_SECONDS, 0.0 if active_low else vdd),
                        (RESET_RELEASE_SECONDS + RAMP_SECONDS, vdd if active_low else 0.0)]
        lines.append('V%s_%s %s 0 %s' % (prefix, control, nodes[control], pwl(reset_points)))
        capture_d = state['q']
        data_points = [(0.0, capture_d * vdd), (FINAL_START_SECONDS, capture_d * vdd),
                       (FINAL_START_SECONDS + RAMP_SECONDS, state['d'] * vdd)]
        invalid = [name for name in ports if name not in (control, 'D', 'CLK', 'Q', 'VDD', 'VSS')]
        require(not invalid, 'unexpected extracted netlist ports: %r' % (invalid,))
        lines.append('V%s_D %s 0 %s' % (prefix, nodes['D'], pwl(data_points)))
        # Leave a full high phase for the extracted cell to capture the state
        # before measuring quiet leakage. The trailing edge must precede final D.
        high_end = CAPTURE_EDGE_SECONDS + RAMP_SECONDS
        if request.get('sourceProvenance', {}).get('thresholdVariant'):
            high_end += 5e-9
        clock_points = [(0.0, 0.0), (CAPTURE_EDGE_SECONDS, 0.0),
                        (CAPTURE_EDGE_SECONDS + RAMP_SECONDS, vdd),
                        (high_end, vdd), (high_end + RAMP_SECONDS, 0.0),
                        (FINAL_START_SECONDS, state['clk'] * vdd)]
        if clock_points[2] == clock_points[3]:
            del clock_points[3]
        lines.append('V%s_CLK %s 0 %s' % (prefix, nodes['CLK'], pwl(clock_points)))
        lines.append('X%s %s %s' % (prefix, ' '.join(nodes[name] for name in ports), cell))
    lines += ['.control', 'set noaskquit', 'set numdgt=15', 'set wr_singlescale',
              'tran %.17g %.17g' % (STEP_SECONDS, STOP_SECONDS)]
    for index in range(len(states)):
        for sample_index, sample in enumerate(SAMPLES):
            lines.append('meas tran cb_s%d_i%d find i(Vs%d_vdd) at=%.17g' % (index, sample_index, index, sample))
            lines.append('meas tran cb_s%d_v%d find v(s%d_Q) at=%.17g' % (index, sample_index, index, sample))
    lines += ['quit', '.endc', '.end']
    deck = output_dir / 'leakage.cir'
    deck.write_text('\n'.join(lines) + '\n')
    return deck, states


def measure(request, output, timeout=420):
    """Run the real transient leakage measurement on the request's extracted netlist."""
    require(isinstance(request, dict) and request.get('schemaVersion') == REQUEST_SCHEMA,
            'unsupported DFF producer request schema')
    verify(request)
    output = Path(output).resolve()
    require(not output.exists(), 'fresh leakage evidence output directory required')
    output.mkdir(parents=True)
    ngspice = Path(request['ngspice']['path']).resolve()
    require(ngspice.is_file() and ngspice.name, 'ngspice unavailable')
    require(str(ngspice) == NGSPICE, 'unexpected ngspice executable')
    (output / 'model.spice').write_text(_wrapper(request['models'], request['modelEntry']['path'], request['modelSection']))
    _normalized_netlist(request['extractedNetlist']['path'], output / 'simulation.sp')
    deck, states = _deck(request, output)
    started = subprocess.run([str(ngspice), '-b', str(deck)], cwd=output, capture_output=True, text=True, timeout=timeout)
    log = started.stdout + '\n' + started.stderr
    (output / 'ngspice.log').write_text(log)
    require(started.returncode == 0 and not re.search(r'(?im)^\s*(?:error|fatal|(?:run|tran) simulation\(s\) aborted|doAnalyses:|timestep too small)', log),
            'leakage ngspice failed')
    measured = {}
    for line in log.splitlines():
        match = re.match(r'^\s*(cb_s\d+_[iv]\d+)\s*=\s*([^\s]+)', line)
        if match:
            require(match.group(1) not in measured, 'duplicate measurement')
            measured[match.group(1)] = float(match.group(2))
    require(len(measured) == len(states) * len(SAMPLES) * 2, 'incomplete leakage measurements')
    vdd = request['conditions']['vddV']
    records = []
    for index, state in enumerate(states):
        currents = [-vdd * measured['cb_s%d_i%d' % (index, sample_index)] for sample_index in range(len(SAMPLES))]
        voltages = [measured['cb_s%d_v%d' % (index, sample_index)] for sample_index in range(len(SAMPLES))]
        require(all(math.isfinite(value) for value in currents + voltages), 'nonfinite leakage measurement')
        require(all(abs(voltage - state['q'] * vdd) <= 0.1 * vdd for voltage in voltages), 'measured Q state differs')
        reference = currents[-1]
        require(reference >= 0, 'negative measured leakage')
        require(all(abs(current - reference) <= max(1e-12, abs(reference) * 0.05) for current in currents),
                'measured leakage did not settle')
        records.append({'q': state['q'], 'd': state['d'], 'clk': state['clk'],
                        'leakageWatts': reference, 'sampleLeakageWatts': currents,
                        'sampleOutputVolts': voltages})
    evidence = {
        'schemaVersion': LEAKAGE_SCHEMA,
        'cellName': request['cellName'],
        'conditions': request['conditions'],
        'netlist': request['extractedNetlist'],
        'simulationNetlist': ref(str(output / 'simulation.sp')),
        'unitNormalization': 'explicit u-suffixed w/l/nf converted to unitless micron numerics under .option scale=1u (binned models require unitless instance geometry)',
        'models': request['models'],
        'modelEntry': request['modelEntry'],
        'modelSection': request['modelSection'],
        'ngspice': ref(str(ngspice)),
        'states': records,
        'stateCount': len(records),
        'method': 'ngspice transient: reset assertion then capture edge then held final D/CLK state; '
                  'supply current sampled on a settled plateau',
        'measurementWindows': {'transientStopSeconds': STOP_SECONDS, 'sampleSeconds': list(SAMPLES),
                               'resetReleaseSeconds': RESET_RELEASE_SECONDS,
                               'captureEdgeSeconds': CAPTURE_EDGE_SECONDS},
        'powerSignConvention': 'delivered power is -VDD*I(VDD)',
        'deck': ref(str(deck)),
        'log': ref(str(output / 'ngspice.log')),
        'writerSha256': sha(str(Path(__file__).resolve())),
        'limitations': [
            'Declared static leakage only; no dynamic power, reliability or signoff claim.',
            'Four declared Q x D quiet states (CLK low, async control inactive) measured on the declared extracted netlist.',
        ],
    }
    evidence_path = output / 'leakage-evidence.json'
    evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'DFF_LEAKAGE_MEASURED', 'states': len(records),
                      'evidence': ref(str(evidence_path))}, sort_keys=True))


def finalize(request, leakage, output, timing=None):
    require(isinstance(request, dict) and request.get('schemaVersion') == REQUEST_SCHEMA,
            'unsupported DFF producer request schema')
    require(not Path(output).exists(), 'fresh finalized request file required')
    verify(request)
    evidence = json.loads(Path(leakage).read_text())
    require(evidence.get('schemaVersion') == LEAKAGE_SCHEMA, 'invalid leakage evidence schema')
    verify(evidence)
    require(evidence['cellName'] == request['cellName'], 'leakage evidence cell differs')
    require(evidence['conditions'] == request['conditions'], 'leakage evidence conditions differ')
    require(evidence['netlist'] == request['extractedNetlist'], 'leakage evidence netlist differs')
    require(evidence['modelEntry'] == request['modelEntry'], 'leakage evidence model entry differs')
    require(evidence['models'] == request['models'], 'leakage evidence model closure differs')
    require(evidence['stateCount'] == 4 and len(evidence['states']) == 4, 'incomplete leakage state inventory')
    finalized = dict(request)
    finalized['leakageEvidence'] = ref(leakage)
    if timing is not None:
        timing_evidence = json.loads(Path(timing).read_text())
        require(timing_evidence.get('schemaVersion') == 'acg.sequential-diagnostic.v1' and
                timing_evidence.get('timingSource') == 'measured-on-source' and
                timing_evidence.get('sourceNetlistSha256') == request['netlist']['sha256'],
                'invalid measured timing evidence')
        finalized['timingEvidence'] = ref(timing)
        finalized['timingSource'] = 'measured-on-source'
    Path(output).write_text(json.dumps(finalized, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'DFF_REQUEST_FINAL', 'request': ref(output)}, sort_keys=True))


# Measures clock-to-Q baseline plus setup/hold brackets directly on the declared netlist with
# real ngspice trials, in the same evidence schema as the retained sequential diagnostics.
import math as _math



def _normalized_netlist(source, target):
    """Convert explicit ``u``-suffixed geometry to unitless microns for ngspice binned models."""
    text = Path(source).read_text()
    normalized = re.sub(r'\b(w|l|nf)=([0-9.]+)u\b', lambda match: '%s=%s' % (match.group(1), match.group(2)), text)
    Path(target).write_text(normalized)
    return target

def _timing_ports(request):
    netlist = Path(request['netlist']['path'])
    ports = _netlist_ports(netlist, request['cellName'])
    pins = request['pins']
    require(set(pins.values()) == set(ports), 'request pin map differs from the netlist ports')
    return netlist, ports, pins


def _timing_wrapper(request):
    return _wrapper(request['models'], request['modelEntry']['path'], request['modelSection'])


def _write_timing_deck(request, out, index, kind, direction, offset):
    netlist, ports, pins = _timing_ports(request)
    edge = 3e-9
    dtime = edge - offset if kind == 'setup' else edge + offset
    before, after = (0.0, 1.8) if direction == 'rise' else (1.8, 0.0)

    def transition(time, start, end):
        return '%.15g %.15g %.15g %.15g' % (time - 1e-11, start, time + 1e-11, end)

    if kind == 'setup':
        data = '0 %r %s 4e-9 %r' % (before, transition(dtime, before, after), after)
    else:
        data = '0 %r %s %s 4e-9 %r' % (before, transition(2e-9, before, after), transition(dtime, after, before), before)
    control = request['asyncControl']
    require(control['pin'] == pins['async'] and control['activeLevel'] in ('low', 'high'),
            'inconsistent asynchronous control mapping')
    require(request['conditions']['vddV'] == 1.8, 'this timing protocol requires 1.8 V')
    order = ports
    asserted, released = (0.0, 1.8) if control['activeLevel'] == 'low' else (1.8, 0.0)
    reset = 'PWL(0 %g %s 4e-9 %g)' % (asserted, transition(0.3e-9, asserted, released), released)
    clock = 'PWL(0 0 %s %s %s 4e-9 1.8)' % (
        transition(1e-9, 0, 1.8), transition(1.5e-9, 1.8, 0), transition(edge, 0, 1.8))
    model_entry = Path(request['modelEntry']['path']).resolve()
    model_line = ('.include "%s"' % (model_entry,)) if request.get('modelSection') is None else (
        '.lib "%s" %s' % (model_entry, request['modelSection']))
    lines = ['* ACG real sequential timing trial %d: %s %s offset %r' % (index, kind, direction, offset),
             model_line,
             '.temp %.17g' % request['conditions']['temperatureC'],
             '.param fnoicor=0 sw_stat_mismatch=0',
             '.include "%s"' % (out / 'cell.sp').resolve(),
             'VDD %s 0 1.8' % pins['VDD'],
             'VSS %s 0 0' % pins['VSS'],
             'VCK %s 0 %s' % (pins['CLK'], clock),
             'VD %s 0 PWL(%s)' % (pins['D'], data),
             'VASYNC %s 0 %s' % (pins['async'], reset),
             'Xdut %s %s' % (' '.join(order), request['cellName']),
             'Cload %s 0 8.716644520785195e-15' % pins['Q'],
             '.control', 'set wr_singlescale',
             'tran 2e-12 4n 0 2e-12',
             'wrdata trial-%d.trace v(%s) v(%s) v(%s)' % (index, pins['Q'], pins['CLK'], pins['D']),
             'quit', '.endc', '.end']
    deck = out / ('trial-%d.cir' % index)
    deck.write_text('\n'.join(lines) + '\n')
    return deck


def _read_trace(trace):
    rows = []
    for line in Path(trace).read_text().splitlines():
        parts = line.split()
        if len(parts) >= 2:
            try:
                rows.append((float(parts[0]), float(parts[1])))
            except ValueError:
                continue
    require(len(rows) >= 2, 'incomplete timing trace')
    return rows


def _classify_timing(rows, edge, baseline, direction):
    if direction == 'fall':
        rows = [(time, 1.8 - voltage) for time, voltage in rows]
    before = [v for t, v in rows if edge - 0.2e-9 <= t < edge - 0.03e-9]
    tail = [v for t, v in rows if 3.7e-9 <= t <= 4e-9]
    hit = None
    for (t0, v0), (t1, v1) in zip(rows, rows[1:]):
        if t1 >= edge and v0 < 0.9 <= v1:
            hit = t0 + (t1 - t0) * (0.9 - v0) / (v1 - v0)
            break
    if not before or max(before) > 0.54 or len(tail) < 2 or min(tail) < 1.26 or hit is None:
        return {'pass': False, 'reason': 'invalid initial state, output settling or crossing'}
    delay = hit - edge
    if not _math.isfinite(delay) or delay < 0:
        return {'pass': False, 'reason': 'invalid delay'}
    return {'pass': baseline is None or delay <= baseline * 1.1,
            'clockToQSeconds': delay,
            'limitSeconds': None if baseline is None else baseline * 1.1}


def measure_timing(request, output, timeout=60):
    """Run real ngspice setup/hold/clk-to-Q bracket searches on the declared netlist."""
    require(isinstance(request, dict) and request.get('schemaVersion') == REQUEST_SCHEMA,
            'unsupported DFF producer request schema')
    if request.get('timingSource') != 'measured-on-source':
        raise ValueError('measure-timing requires timingSource=measured-on-source')
    verify(request)
    out = Path(output).resolve()
    require(not out.exists(), 'fresh timing evidence output directory required')
    out.mkdir(parents=True)
    ngspice = Path(request['ngspice']['path']).resolve()
    require(ngspice.is_file(), 'ngspice unavailable')
    (out / 'model.spice').write_text(_timing_wrapper(request))
    _normalized_netlist(request['netlist']['path'], out / 'cell.sp')
    env = {**os.environ, 'OMP_NUM_THREADS': '1'}
    spinit = request.get('spinit')
    if spinit:
        startup = Path(spinit['path']).resolve()
        require(startup.is_file() and sha(startup) == spinit['sha256'], 'invalid pinned spinit')
        (out / 'startup').mkdir()
        shutil.copyfile(startup, out / 'startup' / 'spinit')
        env['SPICE_SCRIPTS'] = str(out / 'startup')
    (out / 'home').mkdir()
    env['HOME'] = str(out / 'home')
    trials = []

    def trial(kind, direction, offset, baseline):
        index = len(trials)
        deck = _write_timing_deck(request, out, index, kind, direction, offset)
        run = subprocess.run([str(ngspice), '-b', deck.name], cwd=out, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        (out / ('trial-%d.log' % index)).write_bytes(run.stdout)
        trace = out / ('trial-%d.trace' % index)
        require(run.returncode == 0 and trace.exists(), 'timing simulator failed trial %d' % index)
        result = _classify_timing(_read_trace(trace), 3e-9, baseline, direction)
        record = {'kind': kind, 'outputDirection': direction, 'offsetSeconds': offset, 'trial': index,
                  **result, 'traceSha256': sha(trace), 'deckSha256': sha(deck),
                  'logSha256': sha(out / ('trial-%d.log' % index))}
        trials.append(record)
        return record

    searches = {}
    for direction in ('rise', 'fall'):
        for kind, start, floor, ceiling in (('setup', -0.2e-9, -1e-9, 1e-9), ('hold', 0.5e-9, -1e-9, 1e-9)):
            baseline_trial = trial(kind, direction, ceiling, None)
            baseline = baseline_trial.get('clockToQSeconds')
            require(_math.isfinite(baseline), 'baseline clock-to-Q not measured for %s %s' % (kind, direction))
            fail_offset = start if kind == 'setup' else -abs(start)
            pass_offset = ceiling if kind == 'setup' else abs(start)
            fail_record = trial(kind, direction, fail_offset, baseline)
            pass_record = trial(kind, direction, pass_offset, baseline)
            require(fail_record['pass'] is False, 'expected failing %s bracket at %r' % (kind, fail_offset))
            require(pass_record['pass'] is True, 'expected passing %s bracket at %r' % (kind, pass_offset))
            for _ in range(20):
                if abs(pass_offset - fail_offset) <= 1e-12:
                    break
                middle = (pass_offset + fail_offset) / 2
                middle_record = trial(kind, direction, middle, baseline)
                if middle_record['pass']:
                    pass_offset = middle
                else:
                    fail_offset = middle
            repeat = [trial(kind, direction, pass_offset, baseline)['trial'] for _ in range(2)]
            directed = [trial(kind, direction, pass_offset - 1e-12, baseline)['trial'],
                        trial(kind, direction, fail_offset + 1e-12, baseline)['trial']]
            searches['%s_%s' % (kind, direction)] = {
                'baselineClockToQSeconds': baseline,
                'failOffsetSeconds': fail_offset,
                'passOffsetSeconds': pass_offset,
                'repeatTrials': repeat,
                'directedTrials': directed,
            }
    conditions = {
        'vddV': 1.8, 'temperatureC': 25, 'fullRampSeconds': 2e-11,
        'loadFarads': 8.716644520785195e-15, 'stepSeconds': 2e-12, 'thresholdV': 0.9,
        'logicLowMaxV': 0.54, 'logicHighMinV': 1.26, 'maxClockToQDegradation': 0.1,
        'cpuPolicy': 'one thread requested through private startup',
    }
    evidence = {
        'schemaVersion': 'acg.sequential-diagnostic.v1',
        'eligibleForFlow': False,
        'timingSource': 'measured-on-source',
        'sourceNetlistSha256': request['netlist']['sha256'],
        'simulationNetlist': ref(str(out / 'cell.sp')),
        'unitNormalization': 'explicit u-suffixed w/l/nf converted to unitless micron numerics under .option scale=1u (binned models require unitless instance geometry)',
        'requestSha256': hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
        'writerSha256': sha(str(Path(__file__).resolve())),
        'ngspiceSha256': sha(str(ngspice)),
        'privateSpinitSha256': spinit['sha256'] if spinit else sha(b''),
        'priorCircuitSha256': request['netlist']['sha256'],
        'modelFiles': {str(model['path']): model['sha256'] for model in request['models']},
        'conditions': conditions,
        'offsetConvention': 'setup=clock minus data; hold=data minus clock',
        'searches': searches,
        'trials': trials,
        'scope': 'Real ngspice setup/hold/clk-to-Q bracket searches on the declared DFF source; no qualification, signoff or LibCharX crosscheck claim.',
        'limitations': ['Single PVT corner TT/1.8V/25C and one load/one slew condition.',
                        'Not a LibCharX crosscheck; declared diagnostic only.'],
    }
    evidence_path = out / 'timing-evidence.json'
    evidence_path.write_text(json.dumps(evidence, indent=2, sort_keys=True) + '\n')
    print(json.dumps({'status': 'DFF_TIMING_MEASURED', 'searches': searches,
                      'trials': len(trials), 'evidence': ref(str(evidence_path))}, sort_keys=True))



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    builder = sub.add_parser('build')
    builder.add_argument('--sources', required=True)
    builder.add_argument('--output', required=True)
    measurer = sub.add_parser('measure')
    measurer.add_argument('--request', required=True)
    measurer.add_argument('--output', required=True)
    measurer.add_argument('--timeout', type=float, default=420)
    finalizer = sub.add_parser('finalize')
    finalizer.add_argument('--request', required=True)
    finalizer.add_argument('--leakage', required=True)
    finalizer.add_argument('--timing', default=None)
    finalizer.add_argument('--output', required=True)
    timer = sub.add_parser('measure-timing')
    timer.add_argument('--request', required=True)
    timer.add_argument('--output', required=True)
    timer.add_argument('--timeout', type=float, default=60)
    args = parser.parse_args()
    if args.command == 'build':
        build(json.loads(Path(args.sources).read_text()), args.output)
    elif args.command == 'measure':
        measure(json.loads(Path(args.request).read_text()), args.output, args.timeout)
    elif args.command == 'measure-timing':
        measure_timing(json.loads(Path(args.request).read_text()), args.output, args.timeout)
    else:
        finalize(json.loads(Path(args.request).read_text()), args.leakage, args.output, args.timing)


if __name__ == '__main__':
    try:
        main()
    except Exception as error:  # noqa: BLE001 - CLI fails closed with one line
        print(json.dumps({'status': 'FAILED', 'error': repr(error)}))
        sys.exit(1)
