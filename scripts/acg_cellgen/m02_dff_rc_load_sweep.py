"""Measure rise/fall CLK-to-Q on extracted 9T DFFs at actual repaired Ibex loads."""
import argparse
import json
import math
import os
from pathlib import Path
import subprocess

from dff_producer import crossings, netlist_ports, ref, require, verify


def stimulus(req, load, step):
    pins = req['pins']
    rc = req['extractedNetlist']['path']
    ports = netlist_ports(rc, req['cellName'])
    require(set(ports) == set(pins.values()), 'PEX ports do not match request')
    require(req['asyncControl']['activeLevel'] == 'low' and req['modelSection'] is None,
            'unsupported extracted DFF protocol')
    return f'''* 9T DFF extracted load response, TT, 25 C
.include "{req['modelEntry']['path']}"
.include "{rc}"
.temp 25
.param fnoicor=0 sw_stat_mismatch=0
.options method=gear maxord=2
VDD {pins['VDD']} 0 1.8
VSS {pins['VSS']} 0 0
VCONTROL {pins['async']} 0 PWL(0 0 1.99n 0 2.01n 1.8)
VCLK {pins['CLK']} 0 PWL(0 0 4.99n 0 5.01n 1.8 7.99n 1.8 8.01n 0 14.99n 0 15.01n 1.8 22.99n 1.8 23.01n 0 29.99n 0 30.01n 1.8)
VD {pins['D']} 0 PWL(0 0 10.99n 0 11.01n 1.8 25.99n 1.8 26.01n 0)
Xdut {' '.join(ports)} {req['cellName']}
Cload {pins['Q']} 0 {load:.16g}p
.control
set wr_singlescale
set numdgt=17
set
tran {step}p 44n 0 {step}p
wrdata waveform.dat v({pins['Q']}) v({pins['CLK']}) v({pins['D']}) v({pins['async']})
quit
.endc
.end
'''


def interpret(trace):
    rows = [list(map(float, line.split())) for line in trace.read_text().splitlines()]
    require(len(rows) > 100 and all(len(row) == 5 and all(map(math.isfinite, row)) for row in rows)
            and all(a[0] < b[0] for a,b in zip(rows, rows[1:])) and rows[-1][0] >= 43.99e-9,
            'incomplete extracted waveform')
    require(all(1.79 < r[4] < 1.81 for r in rows if r[0] >= 3e-9), 'async pin not released')
    results = {}
    for name, start, end, rising in [('rise',14,25,True), ('fall',29,43,False)]:
        window = [row for row in rows if start*1e-9 <= row[0] < end*1e-9]
        require((window[0][1] < .36 and window[-1][1] > 1.44 and window[0][3] > 1.44) if rising
                else (window[0][1] > 1.44 and window[-1][1] < .36 and window[0][3] < .36),
                'wrong pre/post transition state')
        clock, = crossings(window, 2, .9, True)
        fractions = (.2,.5,.8) if rising else (.8,.5,.2)
        times = []
        for fraction in fractions:
            matches = crossings(window, 1, 1.8*fraction, rising)
            require(len(matches) == 1, 'missing or ambiguous output crossing')
            times.append(matches[0])
        lo, mid, hi = times
        require(clock < lo < mid < hi, 'invalid transition chronology')
        results[name] = dict(delayNs=(mid-clock)*1e9,transitionNs=(hi-lo)*1e9)
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('request','loads','out'):
        p.add_argument(name,type=Path)
    p.add_argument('--reuse-from',type=Path, action='append', default=[], help='reuse matching completed decks and traces (repeatable)')
    p.add_argument('--case-timeout',type=int,default=240)
    args = p.parse_args()
    require(0 < args.case_timeout <= 480, 'case budget must be within 1–480 seconds')
    req = json.loads(args.request.read_text())
    for key in ('extractedNetlist','gds','ngspice','models','modelEntry','spinit'):
        verify(req[key])
    item = json.loads(args.loads.read_text())['cells'][req['master']]
    ref_load = item['characterizationRangePf'][0]
    grid = sorted(set([item['rangePf'][0],ref_load,item['medianPf'],item['p95Pf'],item['rangePf'][1]]))
    out = args.out.resolve()
    out.mkdir()
    startup = Path(req['spinit']['path']).parent
    env = dict(os.environ, HOME=str(out),SPICE_SCRIPTS=str(startup),OMP_NUM_THREADS='1')
    receipt = dict(request=ref(args.request),loadSummary=ref(args.loads),extracted=req['extractedNetlist'],
                   conditions=req['conditions'],clockRampPs=20,loadPf=grid,measurements=[],complete=False)
    for index,load in enumerate(grid):
        observed = []
        for step in (10,5):
            run = out / f'load-{index}-step-{step}ps'
            text = stimulus(req,load,step)
            reused = False
            for folder in args.reuse_from:
                previous = folder.resolve()/run.name
                old_deck,old_log,old_trace = (previous/name for name in ('run.cir','ngspice.log','waveform.dat'))
                if all(p.is_file() for p in (old_trace,old_log,old_deck)) and old_deck.read_text() == text and 'ngspice-46+ done' in old_log.read_text():
                    observed.append(dict(stepPs=step,arcs=interpret(old_trace),wave=ref(old_trace),
                                         deck=ref(old_deck),log=ref(old_log)))
                    reused = True
                    break
            if reused:
                continue
            run.mkdir()
            deck = run/'run.cir'
            deck.write_text(text)
            log = run/'ngspice.log'
            with log.open('w') as fh:
                subprocess.run([req['ngspice']['path'],'-b',deck.name],cwd=run,env=env,
                               stdout=fh,stderr=subprocess.STDOUT,timeout=args.case_timeout,check=True)
            trace = run/'waveform.dat'
            observed.append(dict(stepPs=step,arcs=interpret(trace),wave=ref(trace),deck=ref(deck),log=ref(log)))
        error = max(abs(observed[0]['arcs'][d][k]/observed[1]['arcs'][d][k]-1)
                    for d in ('rise','fall') for k in ('delayNs','transitionNs'))
        receipt['measurements'].append(dict(loadPf=load,observed=observed,maxRelativeDifference=error))
        (out/'progress.json').write_text(json.dumps(receipt,indent=2)+'\n')
        require(error <= .05,'timestep comparison exceeds 5%')
    receipt['complete'] = True
    (out/'result.json').write_text(json.dumps(receipt,indent=2)+'\n')


if __name__ == '__main__':
    main()
