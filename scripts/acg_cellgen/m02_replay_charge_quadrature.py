"""Diagnose native charge discrepancies using the archived samples without running a transient."""
import argparse
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import require
from m02_7t_dff_catalog import read, ref, load
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from sequential_latch_capacitance_v1 import trace


def write_raw(path, samples, source, subdivisions):
    count = (len(samples)-1)*subdivisions+1
    with path.open('w') as stream:
        stream.write(f'Title: archived charge replay\nPlotname: Transient Analysis\nFlags: real\n'
                     f'No. Variables: 2\nNo. Points: {count}\nVariables:\n0 time time\n'
                     f'1 i({source}) current\nValues:\n')
        for index, ((ta,va),(tb,vb)) in enumerate(zip(samples,samples[1:])):
            for part in range(subdivisions):
                t = ta+(tb-ta)*part/subdivisions
                v = va+(vb-va)*part/subdivisions
                stream.write(f'{index*subdivisions+part} {t:.17g}\n {v:.17g}\n')
        t,v = samples[-1]
        stream.write(f'{count-1} {t:.17g}\n {v:.17g}\n')


def diagnose(rejection, output):
    report = read(rejection)
    case = load(report['case'])
    published = load(report['fine'])
    capture = load(load(published['selection'])['capture'])
    simulator = checked(load(capture['template'])['ngspice'])
    source = report['source']
    require(source in ('vsup','vret','vin_d','vin_c','vin_ctrl'), 'Unexpected current witness')
    failed = load(report['result'])
    require(published['case']==report['case'] and failed['status']=='ERROR'
            and failed['error']==report['reason']==f"ValueError('native waveform integral mismatch {source}')",
            'Different native event or rejection')
    logged = re.findall(r'(?im)^\s*check_'+source+r'\s*=\s*([0-9e.+-]+)',checked(report['nativeLog']).read_text())
    require(len(logged)==1 and float(logged[0])==report['values']['nativeChargeC'],'Different original native charge')
    names, rows = trace(report['waveform'])
    idx = names.index('i('+source+')')
    samples = [(row[0],row[idx]) for row in rows]
    start,end = case['entry']['plan']['energyInterval']
    column = 'i('+source+')'
    target = report['values']['waveformChargeC']
    segments = []
    for (ta,va),(tb,vb) in zip(samples,samples[1:]):
        lo,hi = max(start,ta),min(end,tb)
        if lo < hi:
            vlo = va+(vb-va)*(lo-ta)/(tb-ta) if lo!=ta else va
            vhi = va+(vb-va)*(hi-ta)/(tb-ta) if hi!=tb else vb
            segments.append((hi-lo)*(vlo+vhi)/2)
    require(math.isclose(sum(segments),target,rel_tol=1e-11,abs_tol=0), 'Archived trapezoid charge differs')
    values = {}
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        for divisions in (1,3,6):
            write_raw(work/'samples.raw',samples,source,divisions)
            deck = (f'archived charge replay\n.control\nload {work}/samples.raw\n'
                    f'meas tran replay integ {column} from={start:.17g} to={end:.17g}\nquit\n.endc\n.end\n')
            (work/'read.cir').write_text(deck)
            cmd = subprocess.run([str(simulator),'-b',str(work/'read.cir')],cwd=work,check=True,
                                 capture_output=True,text=True,timeout=30,env=dict(os.environ,
                                 SPICE_SCRIPTS=str(checked(case['startup']).parent),NGSPICE_MEAS_PRECISION='17'))
            hits = re.findall(r'(?im)^replay\s+=\s*([0-9e.+-]+)',cmd.stdout)
            require(len(hits)==1 and math.isfinite(float(hits[0])), 'Missing native loaded-waveform integral')
            charge = float(hits[0])
            values[str(divisions)] = dict(nativeChargeC=charge,
                 relativeDifference=abs(target-charge)/max(abs(target),abs(charge)) if target or charge else 0)
    require(values['1']['nativeChargeC']==report['values']['nativeChargeC'], 'Original charge witness did not reproduce')
    record(output,dict(scope='quadrature replay of the same piecewise-linear trace',rejection=ref(rejection),
                       simulator=ref(simulator),source=source,interval=[start,end],subdivisions=values,
                       originalTrapezoidChargeC=target,eligibleForFlow=False))
    print(values)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rejection',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    diagnose(args.rejection.resolve(),args.output.resolve())
