"""Measure 7T latch supply leakage on its extracted layout across six reachable states."""
import argparse
import json
import re
import sys
from pathlib import Path

import m02_7t_latch_assembly_v1 as assembly
import m02_latch_measurement_context as context
import m02_7t_latch_physical_v1 as physical

CHECKS = Path('/home/duhaochen/dtco-m2-inputs/latch-leakage-remaining-401ns-v1')


def bench(model, pex, state, step, instance):
    q, d, g = (1.8*state[name] for name in ('Q','D','G'))
    return f'''* 7T latch reachable quiet state, power from VSUP
.include "{model}"
.include "{pex}"
.temp 25
.option method=gear maxord=2
VSUP VDD VSS 1.8
VRET VSS 0 0
VG GATE_N VSS PWL(0 0 9.91666667n 0 10.08333333n {g})
VD D VSS PWL(0 {q} 19.91666667n {q} 20.08333333n {d})
XU {instance}
Cload Q VSS 10f
.control
set numdgt=17
set wr_singlescale
set wr_vecnames
set
tran {step}p 401n 0 {step}p
let supply_power = -1.8*i(VSUP)
meas tran e0 INTEG supply_power FROM=360n TO=380n
meas tran e1 INTEG supply_power FROM=380n TO=400n
wrdata trace.txt v(Q) v(GATE_N) v(D) v(VDD) v(VSS) i(VSUP) i(VRET)
quit
.endc
.end
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--measured-model',type=Path)
    args = parser.parse_args()
    work, out = args.work.resolve(), args.out.resolve()
    cfg, sim, pex, refs = context.common(work,out,args.measured_model)
    refs.update({str(CHECKS/'checks.py'):'218f716663046a7cf4cae9e203703a3e171cd6b99dcd6dbd6baead0bcae3a5e8',
                 str(CHECKS/'timestamp_bounds_ulp_v2.py'):'4a2763febfc65b14feb790d9686cc359f1d659d7f4122b4f981a43dfbd2357e3'})
    refs[str(Path(__file__).resolve())] = assembly.sha(Path(__file__))
    assembly.check_refs(refs)
    sys.path.insert(0,str(CHECKS))
    from checks import analyze_trace, comparable
    nine = work == context.NINE
    master = 'research_hierarchical_latch' if nine else assembly.CELL
    ports = 'VSS Q GATE_N D VDD' if nine else 'VSS D GATE_N Q VDD'
    if not re.search(r'^\.subckt\s+'+re.escape(master)+r'\s+'+ports+r'\s*$',pex.read_text(),re.I|re.M):
        raise ValueError('extracted pin order changed')
    result = dict(gdsSha256=cfg['bindings']['gds']['sha256'] if nine else physical.GDS_SHA,inputs=refs,states={},complete=False,
                  voltageV=1.8,temperatureC=25,corner='tt',loadFf=10,windowsNs=[[360,380],[380,400]])
    for g,d,q in [(0,0,0),(0,1,1),(1,0,0),(1,0,1),(1,1,0),(1,1,1)]:
        state = dict(G=g,D=d,Q=q)
        name = f'G{g}D{d}Q{q}'
        cases = []
        for step in (80,40):
            case = out/f'{name}-{step}ps'
            case.mkdir()
            deck = case/'bench.cir'
            deck.write_text(bench(cfg['models']['entry']['path'],pex,state,step,ports+' '+master))
            assembly.run(case,'ngspice',[str(sim),'-b',str(deck)],120)
            log = (case/'ngspice.log').read_text()
            if not re.search(r'(?m)^\s*num_threads\s+1\s*$',log):
                raise ValueError('missing one-thread simulator observation')
            trace = case/'trace.txt'
            rows = [list(map(float,line.split())) for line in trace.read_text().splitlines()[1:]]
            metrics = analyze_trace(rows,state,step*1e-12)
            measured = [float(re.search(r'(?mi)^e'+str(i)+r'\s*=\s*([0-9e.+-]+)',log)[1])/20e-9 for i in range(2)]
            integrated = [w['supplyPowerW'] for w in metrics['windows']]
            valid = all(p>=0 and comparable(p,n) for p,n in zip(integrated,measured)) and metrics['quietCheck'] is True
            cases.append(dict(stepPs=step,deck=assembly.ref(deck),wave=assembly.ref(trace),log=assembly.ref(case/'ngspice.log'),
                              waveformWatts=integrated,nativeWatts=measured,windows=metrics['windows'],valid=valid))
        passed = all(c['valid'] for c in cases) and all(comparable(a,b) for a,b in zip(cases[0]['waveformWatts'],cases[1]['waveformWatts']))
        result['states'][name] = dict(cases=cases,passed=passed)
        assembly.put(out/'progress.json',result)
    assembly.check_refs(refs)
    if not nine:
        physical.prerequisite(work)
    result['complete'] = all(s['passed'] for s in result['states'].values())
    assembly.put(out/'result.json',result)
    if not result['complete']:
        raise ValueError('one or more states failed power convergence')


if __name__ == '__main__':
    main()
