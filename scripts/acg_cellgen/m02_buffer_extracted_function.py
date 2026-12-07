"""Replay the M02 buffer on its extracted RC netlist and sampled transistor model."""
import argparse
import math
import os
from pathlib import Path
import subprocess
from tempfile import mkdtemp

from m02_7t_latch_measure_v1 import TEMPLATE
from m02_interdigit_nand_route import checked, read, ref, save


def replay(physical, extraction, model, *, invert=False):
    pv = read(physical)
    ev = read(extraction)
    gds = checked(pv['gds'])
    netlist = checked(ev['rawExtractedNetlist'])
    if not (pv['physicalPass'] and pv['lvsPass'] and pv['returnCode'] == 0
            and pv['markersByRule'] == {} and ev['status'] == 'PASS'
            and ev['extractionScope'] == 'parasitic-rc' and ev['parasiticsIncluded']
            and ev['gdsSha256'] == ref(gds)['sha256']
            and ev['extractedNetlistSha256'] == ref(netlist)['sha256']):
        raise ValueError('Physical and RC evidence must refer to one verified layout')
    lines = netlist.read_text().splitlines()
    [header] = [line.split() for line in lines if line.lower().startswith('.subckt ')]
    _, master, *ports = header
    summary = read(checked(pv['summary']))
    if summary['gds_hash'] != 'sha256:'+ref(gds)['sha256'] or master != summary['layout_topcell']:
        raise ValueError('Extracted master differs from independent physical verification')
    if sorted(ports) != ['A', 'VDD', 'VSS', 'Y']:
        raise ValueError('Unexpected extracted master or terminals')
    if invert and master!='m02_interdigit_nand2_2_inv':
        raise ValueError('Unexpected derived inverter master')
    manifest = model.parent/'variant-manifest.json'
    model_files = [checked(dict(path=str(model.parent/item['path']),sha256=item['sha256']))
                   for item in read(manifest)['files']]
    includes = [model.parent/line.split('"')[1] for line in model.read_text().splitlines()
                if line.lower().startswith('.include "')]
    if set(model_files) != {model,*includes}:
        raise ValueError('Simulator model files differ from the variant inventory')
    cfg = read(TEMPLATE)
    sim = checked(cfg['bindings']['simulator'])
    startup = checked(cfg['ngspiceStartup'])
    output = Path(mkdtemp(dir=extraction.parent.parent, prefix='functional-'))
    (output/'spinit').write_bytes(startup.read_bytes())
    deck = output/'buffer.cir'
    deck.write_text(f"""* Sampled buffer functional replay
.lib "{model}" tt
.include "{netlist}"
.temp 25
VDD VDD 0 1.8
VSS VSS 0 0
Vin A 0 PWL(0 0 2n 0 2.05n 1.8 5n 1.8 5.05n 0 8n 0 8.05n 1.8)
Xdut {' '.join(ports)} {master}
Cload Y 0 10f
.control
set wr_singlescale
set wr_vecnames
tran 10p 11n 0 10p
wrdata trace.dat v(A) v(Y)
quit
.endc
.end
""")
    with (output/'ngspice.log').open('w') as log:
        subprocess.run([str(sim), '-b', deck.name], cwd=output, stdout=log,
                       stderr=subprocess.STDOUT, check=True, timeout=60,
                       env=dict(os.environ, HOME=str(output), SPICE_SCRIPTS=str(output), OMP_NUM_THREADS='1'))
    trace = output/'trace.dat'
    names, *data = trace.read_text().splitlines()
    rows = [tuple(map(float, line.split())) for line in data]
    if (names.lower().split() != ['time','v(a)','v(y)'] or not rows
            or any(len(row) != 3 or not all(map(math.isfinite,row)) for row in rows)
            or any(b[0] <= a[0] for a,b in zip(rows,rows[1:]))
            or rows[-1][0] < 10.99e-9):
        raise ValueError('Incomplete transient trace')
    samples = []
    for ns, level in [(1,0),(4,1),(7,0),(10,1)]:
        t, a, y = min(rows,key=lambda row:abs(row[0]-ns*1e-9))
        expected = 1-level if invert else level
        ok = (abs(t-ns*1e-9) <= 10.1e-12 and (a>=1.26 if level else a<=0.54)
              and (y>=1.26 if expected else y<=0.54))
        samples.append(dict(timeSeconds=t,inputVolts=a,outputVolts=y,expected=expected,passed=ok))
    inputs = [physical,extraction,manifest,sim,startup,netlist,gds,deck,trace,*model_files]
    passed = all(s['passed'] for s in samples)
    result = output/'functional.json'
    save(result,dict(passed=passed, samples=samples, modelScale=read(manifest)['scale'],
                     resistors=sum(s.startswith('R') for s in lines),
                     capacitors=sum(s.startswith('C') for s in lines),inputs=[ref(p) for p in inputs]))
    print(result,flush=True)
    return passed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('physical','extraction','model'):
        parser.add_argument(name,type=lambda s:Path(s).resolve())
    raise SystemExit(0 if replay(**vars(parser.parse_args())) else 3)
