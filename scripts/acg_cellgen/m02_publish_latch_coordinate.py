"""Assemble a measured latch coordinate and dispatch it via the ordinary single-cell workflow."""
import argparse
from pathlib import Path
import subprocess
import sys

from m02_platform_environment import platform_env
from m02_sample_latch import measured_timing_result
from m02_7t_latch_constraint import constraint_attempt
from m02_7t_dff_catalog import load, read

tools = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
for name in ('seed','measurements','charge_request','model_request','out'):
    parser.add_argument(name,type=Path)
parser.add_argument('--height',type=int,choices=(7,9),required=True)
parser.add_argument('--geometry-audit',type=Path)
parser.add_argument('--high-pulse',type=Path,help='Reuse an acquired isolation result after waveform verification')
parser.add_argument('--leakage',type=Path,help='Independent six-state results from the selected measurement protocol')
parser.add_argument('--short-pulse-control',type=Path,help='Verify the short-pulse reopening response against the published cell')
parser.add_argument('--design',type=Path,help='Recorded DOE design for a sampled coordinate')
parser.add_argument('--point',help='Exact design point to publish')
args = parser.parse_args()
if bool(args.design) != bool(args.point):
    parser.error('Supply both --design and --point')
seed, measurements, charge, model, out = [p.resolve() for p in
    (args.seed,args.measurements,args.charge_request,args.model_request,args.out)]
cell = f'ibex_latch_n_{args.height}t'
entry, = [e for e in read(seed/'experimental-catalog.json')['cells'] if e['id']==cell]
cfg = load(entry['config'])
layout = cfg['layoutGeneration']['request']
load(layout)
scale = read(model)['sourceProvenance']['thresholdVariant']['scale']
leakage = args.leakage.resolve() if args.leakage else measurements/'leakage-independent/leakage.json'
needed = [charge, leakage, measured_timing_result(measurements)]
for arc in ('setup_D_fall','setup_D_rise','hold_D_fall','hold_D_rise','pulse_G_low'):
    needed.append(constraint_attempt(measurements/'constraints',arc)/'result.json')
missing = [str(p) for p in needed if not p.is_file()]
if missing:
    parser.exit(2,'Awaiting measurement files:\n'+'\n'.join(missing)+'\n')
out.mkdir()
def run(script,*arguments):
    subprocess.run([sys.executable,str(tools/script),*map(str,arguments)],check=True)

high_pulse = args.high_pulse or constraint_attempt(measurements/'constraints','pulse_G_high')/'result.json'
if not args.high_pulse and (not high_pulse.exists() or 'transparentControl' not in read(high_pulse)):
    from m02_7t_latch_constraint import ROOT
    physical = Path(load(layout)['cell']['pex']['path']).parents[2] if args.height == 7 else ROOT
    run('m02_7t_latch_constraint.py',physical,out/'high-pulse','pulse_G_high','--measured-model',model)
    high_pulse = out/'high-pulse/result.json'
run('m02_7t_latch_energy.py',charge,out/'energy')
audit = ['--geometry-audit',args.geometry_audit.resolve()] if args.geometry_audit else []
run('m02_7t_latch_request.py',measurements,layout['path'],out/'energy',leakage,out/'request.json','--measured-model',model,'--high-pulse',high_pulse.resolve(),*audit)
producer = 'm02_paired_latch_producer.py' if read(out/'energy/request.json').get('powerStateReference') == 'output-pin' else 'latch_producer.py'
run(producer,'--input',out/'request.json','--output',out/'producer')
run('m02_bind_coordinate_templates.py',seed,out/'catalog',out)
env = dict(platform_env(),M02_CATALOG_DIR=str(out/'catalog'),M02_CELL=cell,M02_CELL_VTH0_SCALE=scale,
           M02_CELL_WORKFLOW_OUT=str(out/'workflow'),M02_KEEP_WORK='1')
if args.design:
    env.update(M02_CELL_DESIGN=str(args.design.resolve(strict=True)),M02_CELL_POINT=args.point)
subprocess.run(['node','--import','tsx',str(tools/'run-real-cell-workflow.mjs')],env=env,cwd=tools.parents[1],check=True)
run('m02_verify_latch_publication.py',out/'workflow',out/'producer',out/'published-check.json')

if read(out/'energy/request.json').get('powerStateReference')=='output-pin':
    run('m02_read_latch_power.py',out,out/'power-readback','--publication')
    run('m02_latch_paired_liberty.py',out,out/'paired-liberty')

if args.short_pulse_control:
    run('m02_latch_reopen_delay.py',args.short_pulse_control.resolve(),high_pulse.resolve(),
        out/'short-pulse-response','--publication',out)
