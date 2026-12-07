"""Extract an interdigit tie layout once and exercise it on its sampled transistor model."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import mkdtemp

from m02_7t_fold_inverter_measure import verify_buffer_layout_point
from m02_7t_latch_measure_v1 import TEMPLATE
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save


def evaluate(physical, point):
    pv = read(physical)
    strap = read(physical.parent/'strap-request.json')
    parent_path = checked(strap['physical'])
    donor = read(parent_path)
    plan = load(donor['plan'])
    design = checked(plan['design'])
    verify_buffer_layout_point(design,plan,donor,point)
    pin = strap['pin']
    master = strap['target']
    ports = [pin,'VDD','VSS']
    summary = load(pv['summary'])
    gds = checked(pv['gds'])
    if (pin not in ('HI','LO') or pv['physicalPass'] is not True or not summary['pass']
            or summary['layout_topcell'] != master or summary['gds_hash'] != 'sha256:'+ref(gds)['sha256']
            or sorted(summary['lvs']['pin_bindings']['pairs']) != sorted([p,p,'Match'] for p in ports)
            or checked(pv['route']) != parent_path):
        raise ValueError('Constant layout provenance or verified ports differ')
    cell, = [c for c in load(read(design)['catalog'])['cells']
             if c['height']==plan['variables']['cell_height_tracks'] and c['function']=='TIE'+pin]
    config = load(cell['config'])
    runtime = config['charRuntime']
    request = load(runtime['pexTemplate'])
    request.update(cell=master,ports=ports,substrateNet='VSS',gds=pv['gds'])
    out = physical.parent/'electrical'
    out.mkdir(exist_ok=True)
    stage = runpy.run_path(str(design.parent/'m02-30-dual-nand-v1/characterize.py'))['stage']
    with (out/'pex.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        evidence = stage(out,'pex',request,runtime['pexInterpreter'],runtime['pexDriver'],'extraction-evidence.json',180)
    ev = read(evidence)
    netlist = checked(ev['rawExtractedNetlist'])
    if (ev['status']!='PASS' or ev['extractionScope']!='parasitic-rc' or not ev['parasiticsIncluded']
            or ev['gdsSha256']!=pv['gds']['sha256'] or ev['extractedNetlistSha256']!=ref(netlist)['sha256']):
        raise ValueError('Extraction does not match verified GDS')
    lines = netlist.read_text().splitlines()
    header, = [line.split() for line in lines if line.upper().startswith('.SUBCKT ')]
    components = {kind:sum(line.startswith(kind) for line in lines) for kind in ('X','R','C')}
    if header[1]!=master or sorted(header[2:])!=sorted(ports) or min(components.values())<1:
        raise ValueError('Incomplete extracted circuit')
    measured = read(parent_path.parent/'electrical'/point/'receipt.json')
    variables, = [r['variables'] for r in read(design)['points'] if r['pointId']==point]
    manifest = checked(measured['model'])
    variant = read(manifest)
    if (measured['point']!=point or measured['variables']!=variables or measured['design']!=ref(design)
            or variant['scale']!=str(variables['vth0Scale'])
            or variant['sourceInventorySha256']!=config['assets']['modelInventory']['sha256']):
        raise ValueError('Sampled model differs from design')
    files = [checked(dict(path=str(manifest.parent/r['path']),sha256=r['sha256'])) for r in variant['files']]
    model = manifest.parent/checked(config['assets']['modelEntry']).name
    if model not in files:
        raise ValueError('Missing model entry')
    sim = checked(read(TEMPLATE)['bindings']['simulator'])
    startup = checked(read(TEMPLATE)['ngspiceStartup'])
    trial = Path(mkdtemp(dir=out,prefix=point+'-'))
    (trial/'spinit').write_bytes(startup.read_bytes())
    deck = trial/'check.cir'
    instances = []
    for name in ['loaded','unloaded']:
        nodes = [name if p==pin else 'v'+name if p=='VDD' else '0' for p in header[2:]]
        instances.extend([f'V{name} v{name} 0 1.8',f'X{name} {" ".join(nodes)} {master}'])
    opposing = '0' if pin=='HI' else 'vloaded'
    deck.write_text('\n'.join(['* Post-layout constant cells at TT, 25 C',f'.lib "{model}" tt',
        f'.include "{netlist}"','.temp 25',*instances,f'Rload loaded {opposing} 100k','.control',
        'set wr_singlescale','op','wrdata levels.dat v(loaded) v(unloaded) i(Vunloaded)','quit','.endc','.end','']))
    with (trial/'ngspice.log').open('w') as log:
        subprocess.run([sim,'-b',deck.name],cwd=trial,stdout=log,stderr=subprocess.STDOUT,timeout=60,check=True,
                       env=dict(os.environ,HOME=str(trial),SPICE_SCRIPTS=str(trial)))
    _,loaded,unloaded,current = map(float,(trial/'levels.dat').read_text().split())
    bounds = (1.26,1.81) if pin=='HI' else (-0.01,0.54)
    passed = all(bounds[0]<=v<=bounds[1] for v in (loaded,unloaded)) and math.isfinite(current) and current<=0
    save(trial/'result.json',dict(passed=passed,point=point,variables=variables,physical=ref(physical),
         extraction=ref(evidence),netlist=ref(netlist),components=components,modelManifest=ref(manifest),
         deck=ref(deck),log=ref(trial/'ngspice.log'),levels=ref(trial/'levels.dat'),simulator=ref(sim),startup=ref(startup),
         loadedVolts=loaded,unloadedVolts=unloaded,unloadedSupplyWatts=-1.8*current))
    print(trial/'result.json',passed,flush=True)
    return passed


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('physical',type=Path)
    parser.add_argument('point')
    args=parser.parse_args()
    raise SystemExit(0 if evaluate(args.physical.resolve(),args.point) else 3)
