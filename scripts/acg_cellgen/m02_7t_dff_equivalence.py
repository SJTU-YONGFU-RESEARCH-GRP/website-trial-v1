"""Compare fresh schematic and KPEX waveforms under the same directed DFF stimulus."""
import argparse
import json
import math
import os
from pathlib import Path
import re

import dff_fallback_postlayout as protocol
import m02_7t_latch_assembly_v1 as audit
from m02_7t_latch_measure_v1 import TEMPLATE
import sequential_direct as direct


def run_case(folder, sim, models, netlist, cell, controls, variant):
    folder.mkdir()
    text = netlist.read_text()
    matches = re.findall(r'^\.subckt\s+' + re.escape(cell) + r'\s+([^\n]+)', text, flags=re.I | re.M)
    if len(matches) != 1 or sorted(matches[0].split()) != sorted(controls):
        raise ValueError('Unexpected DFF subcircuit or ports')
    if folder.name == 'schematic':
        if not re.search(r'(?im)^\.option\s+scale=1u\s*$', models.read_text()):
            raise ValueError('Expected model dimensions in micrometres')
        text, count = re.subn(r'(?i)\b([wl]=[0-9]+(?:\.[0-9]+)?)u(?=\s|$)', r'\1', text)
        if count != 140:
            raise ValueError('Expected explicit micrometre W/L on all 70 schematic devices')
    instance = 'Xdut ' + ' '.join(matches[0].split()) + ' ' + cell
    deck = protocol.deck(models, text, instance, variant)
    if deck.count('tran 5p 120n 0 5p') != 1:
        raise ValueError('Unexpected base stimulus time step')
    (folder / 'test.cir').write_text(deck.replace('tran 5p 120n 0 5p', 'tran 20p 120n 0 20p'))
    audit.run(folder, 'ngspice', [str(sim), '-b', 'test.cir'], 480, 12)
    trace = folder / 'trace.dat'
    rows = protocol.rows(trace)
    if len(rows) < 2 or rows[-1][0] < 119.99e-9 or any(
        not all(map(math.isfinite, row)) or i and row[0] <= rows[i-1][0] for i, row in enumerate(rows)
    ):
        raise ValueError('Incomplete or invalid simulation trace')
    return rows, {p.name: audit.ref(p) for p in (folder/'test.cir', folder/'ngspice.log', trace)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('extraction', type=Path)
    args = parser.parse_args()
    base = args.extraction.resolve()
    receipt = json.loads((base/'receipt.json').read_text())
    refs = {v['path']: v['sha256'] for v in receipt.values() if isinstance(v, dict) and 'path' in v}
    audit.check_refs(refs)
    request = json.loads(Path(receipt['request']['path']).read_text())
    work = Path(receipt['gds']['path']).parent
    refs[str(work/'reference.sp')] = json.loads(Path(receipt['pv']['path']).read_text())['inputs'][str(work/'reference.sp')]
    cfg = json.loads(TEMPLATE.read_text())
    inventory = {}
    direct.validate_closure([direct.pinned(v, inventory) for v in cfg['models']['files']], inventory)
    sim = direct.pinned(cfg['bindings']['simulator'], inventory)
    startup = direct.pinned(cfg['ngspiceStartup'], inventory)
    models = direct.pinned(cfg['models']['entry'], inventory)
    refs.update({p: v['sha256'] for p, v in inventory.items()})
    audit.check_refs(refs)
    out = base/'functional-um'
    out.mkdir()
    (out/'spinit').write_bytes(startup.read_bytes())
    os.environ.update(HOME=str(out), SPICE_SCRIPTS=str(out))
    ports = request['ports']
    variant = 'set' if 'SN' in ports else 'reset'
    args = (request['cell'], ports, variant)
    pre, pre_refs = run_case(out/'schematic', sim, models, work/'reference.sp', *args)
    post, post_refs = run_case(out/'extracted', sim, models, Path(receipt['netlist']['path']), *args)
    checks = []
    for ns, bit, purpose in (protocol.SAMPLES_SET if variant == 'set' else protocol.SAMPLES_RESET):
        target = ns*1e-9
        before, after = [min(rows, key=lambda row: abs(row[0]-target)) for rows in (pre, post)]
        logic = all(v <= protocol.LOW_MAX if bit == 0 else v >= protocol.HIGH_MIN for v in (before[1], after[1]))
        passed = (logic and max(abs(before[0]-target), abs(after[0]-target)) <= 20.1e-12
                  and abs(before[1]-after[1]) <= protocol.TOLERANCE)
        checks.append(dict(timeNs=ns, purpose=purpose, expected=bit, before=before, after=after, passed=passed))
    audit.check_refs(refs)
    passed = all(c['passed'] for c in checks)
    audit.put(out/'receipt.json', dict(status='PASS' if passed else 'FAIL', criterion='directed nominal function',
              inputs=refs, schematic=pre_refs, extracted=post_refs, checks=checks, stepPs=20))
    if not passed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
