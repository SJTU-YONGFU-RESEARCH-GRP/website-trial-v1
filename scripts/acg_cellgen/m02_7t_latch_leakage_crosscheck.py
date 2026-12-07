"""Replay all six quiet states via the pinned LibCharX acquisition and promotion reader."""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

from m02_7t_latch_assembly_v1 import check_refs, put, ref, sha
from m02_7t_latch_leakage import CHECKS
from m02_7t_latch_physical_v1 import GDS_SHA
from sequential_latch_promotion_v1 import leakage_value, references

STATES = ('G0D0Q0', 'G0D1Q1', 'G1D0Q0', 'G1D0Q1', 'G1D1Q0', 'G1D1Q1')
PYTHON = '/home/duhaochen/LibCharX/.venv/bin/python'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('direct', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--nine-track',action='store_true')
    args = parser.parse_args()
    source, out = args.direct.resolve(), args.out.resolve()
    direct = json.loads(source.read_text())
    expected_gds = GDS_SHA
    if args.nine_track:
        from m02_7t_latch_measure_v1 import TEMPLATE
        binding = json.loads(TEMPLATE.read_bytes())['bindings']['gds']
        check_refs({binding['path']:binding['sha256']})
        expected_gds = binding['sha256']
    if direct['gdsSha256'] != expected_gds or not direct['complete'] or set(direct['states']) != set(STATES):
        raise ValueError('expected completed six-state direct acquisition for selected latch GDS')
    check_refs(direct['inputs'])
    lock = CHECKS / 'lock.json'
    check_refs({lock:'54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed'})
    inventory = json.loads(lock.read_text())['files']
    check_refs(inventory)
    out.mkdir(parents=True, exist_ok=False)
    for name in ('acquire.py','checks.py','timestamp_bounds_ulp_v2.py'):
        shutil.copyfile(CHECKS/name, out/name)
        check_refs({out/name:inventory[str(CHECKS/name)]})
    (out/'runtime').symlink_to(CHECKS/'runtime',target_is_directory=True)
    sys.path.insert(0,str(out))
    from checks import comparable
    pairs = {}
    for name in STATES:
        s = direct['states'][name]
        references(s)
        coarse, fine = s['cases']
        if not s['passed'] or not all(c['valid'] for c in s['cases']) or [coarse['stepPs'],fine['stepPs']] != [80,40]:
            raise ValueError('direct acquisition incomplete: '+name)
        state = dict(id=name,G=int(name[1]),D=int(name[3]),Q=int(name[5]))
        text = Path(fine['deck']['path']).read_text()
        deck = out/(name+'.cir')
        if text.count('.control') != 1:
            raise ValueError('unexpected control block')
        deck.write_text(text.replace('.control','.save v(Q) v(GATE_N) v(D) v(VDD) v(VSS) i(VSUP) i(VRET)\n.control'))
        case = dict(state=state,path='libcharx',stepSeconds=40e-12,deck=str(deck),sha256=sha(deck))
        request = out/(name+'-request.json')
        put(request,case)
        native = out/(name+'-libcharx')
        subprocess.run([PYTHON,str(out/'acquire.py'),str(request),str(native)],check=True,timeout=150)
        independent = json.loads((native/'case.json').read_text())
        windows = independent['metrics']['windows']
        if len(windows)!=2 or not all(comparable(a,b['supplyPowerW']) is True for a,b in zip(fine['waveformWatts'],windows)):
            raise ValueError('independent/direct quiet windows disagree: '+name)
        observed = out/(name+'-direct.json')
        put(observed,dict(case=dict(state=state,path='direct'),status='PASS',source=ref(source),measurements=s,
                          metrics=dict(quietCheck=True,windows=fine['windows'])))
        files = [observed,deck,request]+[native/file for file in ('case.json','trace.txt','actual.cir','original.cir','native.log','startup/spinit')]
        report = out/(name+'-comparison.json')
        put(report,dict(comparisons={name:'PASS'},runtimeLock=ref(lock),
                        artifacts={str(f.relative_to(out)):sha(f) for f in files}))
        pairs[name] = dict(report=ref(report),direct=ref(observed),independent=ref(native/'case.json'))
        put(out/'progress.json',pairs)
    check_refs(inventory)
    check_refs(direct['inputs'])
    put(out/'leakage.json',pairs)
    put(out/'replay.json',dict(gdsSha256=expected_gds,watts={n:leakage_value(p,n) for n,p in pairs.items()},eligibleForFlow=False))


if __name__=='__main__':
    main()
