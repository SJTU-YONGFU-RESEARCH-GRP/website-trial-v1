#!/usr/bin/env python3
"""Real ngspice probe of the composed 9T DFF cells on their extracted RC netlist.

Measures, from the real KPEX-extracted parasitic-RC netlist of each DFF cell:
  * CLK->Q propagation delay (rise and fall, 50% VDD thresholds) and Q transition time;
  * static supply leakage in two quiet states (Q=0 and Q=1) via an ngspice operating point.

This is a declaration of what was measured: one ngspice path only (no LibCharX crosscheck yet), no
setup/hold, no Liberty, no qualification/Ibex/PPA. The extracted netlist, model closure, ngspice binary
and spinit are hash-bound in the result document.

CLI: dff_sequential_probe.py --cell dff_reset --netlist <extracted.rc.spice> --out DIR
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path('/home/duhaochen/website-trial-v1')
V5 = Path('/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5')
CELLS = {
    'dff_reset': {'subckt': 'research_composed_dff_reset', 'reset_pin': 'RN'},
    'dff_set': {'subckt': 'research_composed_dff_set', 'reset_pin': 'RN'},
}
VDD = 1.8
TEMP = 25
LOAD_FARADS = 8.716644520785195e-15
PERIOD = 4e-9
STEP = 2e-13


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ref(path: Path) -> dict:
    return {'path': str(path), 'sha256': sha(path)}


def model_closure():
    tie = json.loads((V5 / '9t-tiehi/diagnostic-config.json').read_text())
    bridge = json.loads(Path(tie['charRuntime']['bridgeTemplate']['path']).read_text())
    ngspice = Path(bridge['ngspice'])
    startup = bridge['scanLibcharConfig']['ngspiceStartup']
    entry = bridge['scanLibcharConfig']['modelEntry']
    spinit = Path(startup['path'])
    model_entry = Path(entry['path'])
    models = []
    for item in bridge['scanLibcharConfig']['models']:
        model = Path(item['path'])
        if sha(model) != item['sha256']:
            raise SystemExit(f'model differs: {model}')
        models.append(model)
    if sha(spinit) != startup['sha256']:
        raise SystemExit('spinit differs')
    if sha(model_entry) != entry['sha256']:
        raise SystemExit('model entry differs')
    return {'ngspice': ngspice, 'spinit': spinit, 'modelEntry': model_entry, 'models': models}


def subckt_ports(netlist: Path, subckt: str):
    for line in netlist.read_text().splitlines():
        words = line.split()
        if len(words) >= 3 and words[0].lower() == '.subckt' and words[1] == subckt:
            return words[2:]
    raise SystemExit('missing subckt in extracted netlist')


def instance_line(ports, top: str) -> str:
    nodes = [{'VDD': 'VDD', 'VSS': '0', 'D': 'D', 'CLK': 'CLK', 'RN': 'RN', 'Q': 'Q'}[port] for port in ports]
    return 'Xdut ' + ' '.join(nodes) + ' ' + top


def delay_deck(ports, top, models, kind: str, reset_pin: str) -> str:
    # Two clock edges in one run: the first samples D=1 (Q rises), the second samples D=0 (Q falls).
    return f"""* real ngspice probe {top} {kind}
.include "model.spice"
.options method=gear maxord=2
.temp {TEMP}
.include "{models['extracted']}"
{instance_line(ports, top)}
VDD VDD 0 {VDD}
VCLK CLK 0 PWL(0 0 1n 0 1.02n {VDD} 2n {VDD} 2.02n 0 3n 0 3.02n {VDD} 4n {VDD} 4.02n 0 6n 0)
VD D 0 PWL(0 0 0.6n 0 0.62n {VDD} 2.6n {VDD} 2.62n 0 6n 0)
VR {reset_pin} 0 1.8
CLOAD Q 0 {LOAD_FARADS}
.control
set wr_singlescale
tran {STEP} 6n 0 {STEP}
wrdata trace.dat v(Q) v(CLK)
quit
.endc
.end
"""


def leakage_deck(ports, top, models, kind: str, reset_pin: str) -> str:
    d = '0' if kind == 'leak_q0' else '1.8'
    return f"""* real ngspice probe {top} {kind}
.include "model.spice"
.options method=gear maxord=2
.temp {TEMP}
.include "{models['extracted']}"
{instance_line(ports, top)}
VDD VDD 0 {VDD}
VCLK CLK 0 0
VD D 0 {d}
VR {reset_pin} 0 1.8
.control
op
print i(VDD)
quit
.endc
.end
"""


def run_deck(work: Path, name: str, text: str, models) -> subprocess.CompletedProcess:
    deck_path = work / f'{name}.cir'
    deck_path.write_text(text)
    models['trace'] = str(work / 'trace.dat')
    env = {**os.environ, 'SPICE_SCRIPTS': str(work / 'startup'), 'HOME': str(work / 'home'), 'OMP_NUM_THREADS': '1'}
    # ngspice resolves the relative includes inside the model library against the process CWD, so run
    # from the model directory exactly like the real characterization producers do.
    result = subprocess.run([str(models['ngspice']), '-b', str(deck_path)], cwd=str(work), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
    (work / f'{name}.log').write_bytes(result.stdout)
    return result


def read_trace(path: Path):
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            try:
                rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
            except ValueError:
                continue
    return rows


def crossing(rows, series: int, threshold: float):
    found = []
    for i in range(1, len(rows)):
        t0, v0 = rows[i - 1][0], rows[i - 1][series]
        t1, v1 = rows[i][0], rows[i][series]
        if (v0 - threshold) * (v1 - threshold) <= 0 and v0 != v1:
            found.append(t0 + (threshold - v0) * (t1 - t0) / (v1 - v0))
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--cell', required=True, choices=sorted(CELLS))
    parser.add_argument('--netlist', required=True)
    parser.add_argument('--out', required=True)
    args = parser.parse_args()
    cell = CELLS[args.cell]
    extracted = Path(args.netlist)
    if not extracted.is_file():
        raise SystemExit('missing extracted netlist')
    ports = subckt_ports(extracted, cell['subckt'])
    models = model_closure()
    models['extracted'] = str(extracted.resolve())
    out = Path(args.out).resolve()
    work = Path(tempfile.mkdtemp(prefix=f'acg-dff-probe-{args.cell}-'))
    try:
        (work / 'extracted.rc.spice').write_text(extracted.read_text())
        models['trace'] = str(work / 'trace.dat')
        # Reproduce the real characterization workspace: the model closure is copied into the work directory
        # (preserving its relative include tree) and included through a wrapper, exactly like char_bridge does.
        model_root = work / 'model'
        shutil.copytree(models['modelEntry'].parent, model_root)
        wrapper = work / 'model.spice'
        wrapper.write_text(
            '.param fnoicor=0 sw_stat_mismatch=0\n'
            '.option scale=1u\n'
            f'.lib "{model_root / models["modelEntry"].name}" tt\n')
        models['modelEntry'] = model_root / models['modelEntry'].name
        (work / 'startup').mkdir()
        shutil.copyfile(models['spinit'], work / 'startup' / 'spinit')
        (work / 'home').mkdir()
        measurements = {}
        run = run_deck(work, 'delay', delay_deck(ports, cell['subckt'], models, 'delay', cell['reset_pin']), models)
        trace = work / 'trace.dat'
        if run.returncode or not trace.exists():
            shutil.copyfile(work / 'delay.cir', '/tmp/dff-delay.cir')
            shutil.copyfile(work / 'delay.log', '/tmp/dff-delay.log')
            raise SystemExit('ngspice failed: delay')
        rows = read_trace(trace)
        q_cross = crossing(rows, 1, VDD / 2)
        clk_cross = crossing(rows, 2, VDD / 2)
        if len(q_cross) < 2:
            shutil.copyfile(trace, '/tmp/dff-debug.trace')
            shutil.copyfile(work / 'delay.cir', '/tmp/dff-debug.cir')
            shutil.copyfile(work / 'delay.log', '/tmp/dff-debug.log')
            raise SystemExit(f'expected a rise and a fall crossing, got {q_cross}')
        rise_at, fall_at = q_cross[0], q_cross[1]
        transition_times = {}
        for label, start, direction in (('rise', rise_at, 1), ('fall', fall_at, -1)):
            low = crossing(rows, 1, VDD * 0.1) + crossing(rows, 1, VDD * 0.9)
            rising = [c for c in low if c >= start - 0.2e-9][:2]
            transition_times[label] = (rising[1] - rising[0]) if len(rising) == 2 else None
        measurements['delay'] = {
            'qCrossings': q_cross,
            'clockCrossings': clk_cross,
            'delayRiseSeconds': rise_at - 1.01e-9,
            'delayFallSeconds': fall_at - 3.01e-9,
            'qTransitionSeconds': transition_times,
            'simulatedUntilSeconds': rows[-1][0] if rows else None,
            'sampleCount': len(rows),
        }
        trace.unlink()
        for kind in ('leak_q0', 'leak_q1'):
            run = run_deck(work, kind, leakage_deck(ports, cell['subckt'], models, kind, cell['reset_pin']), models)
            text = run.stdout.decode('utf-8', 'replace')
            value = None
            for line in text.splitlines():
                stripped = line.strip()
                fields = stripped.split()
                if not fields or fields[0].startswith(('i(', 'Index', 'i (')):
                    continue
                try:
                    candidate = float(fields[-1])
                except ValueError:
                    continue
                if math.isfinite(candidate):
                    value = candidate
            measurements[kind] = {'supplyCurrentAmps': value, 'logTail': text[-600:]}
    finally:
        shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=False)
    result = {
        'schemaVersion': 'acg.m02-dff-sequential-probe.v1',
        'cell': args.cell,
        'subckt': cell['subckt'],
        'ports': ports,
        'scope': 'Real ngspice transient/dc probe of the composed DFF on its KPEX-extracted parasitic-RC netlist. One simulation path only (no LibCharX crosscheck), no setup/hold, no Liberty, no qualification/Ibex/PPA.',
        'conditions': {'supplyVolts': VDD, 'temperatureC': TEMP, 'loadFarads': LOAD_FARADS, 'clockPeriodSeconds': PERIOD, 'maxTimeStepSeconds': STEP},
        'inputs': {
            'extractedNetlist': ref(extracted),
            'modelEntry': ref(models['modelEntry']),
            'models': [ref(model) for model in models['models']],
            'ngspice': ref(models['ngspice']),
            'spinit': ref(models['spinit']),
        },
        'measurements': measurements,
    }
    (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({'result': ref(out / 'result.json'), 'measurements': {k: {kk: vv for kk, vv in v.items() if kk != 'logTail'} for k, v in measurements.items()}}, indent=2))


if __name__ == '__main__':
    main()
