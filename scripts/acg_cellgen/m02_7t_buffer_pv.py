"""Verify a composed 7T buffer with the frozen independent SKY130 DRC/LVS flow."""
import argparse
import json
import shutil
from pathlib import Path
import m02_7t_latch_pv_v1 as pv

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('work', type=Path)
parser.add_argument('--cpu',type=int,default=41)
args = parser.parse_args()
work = args.work.resolve()
plan = json.loads(pv.SOURCE.read_text())
pv.m.check_refs({str(pv.SOURCE):pv.SOURCE_SHA, **plan['refs']})
assembly = json.loads((work/'assembly.json').read_text())
for key in ('gds','reference','parent','parentNetlist'):
    item = assembly[key]
    pv.m.check_refs({item['path']:item['sha256']})
inputs = work/'pv-inputs'
inputs.mkdir()
(work/'pv-output').mkdir()
# The frozen PV plan uses these container-local input filenames.
for key, name in [('gds','nand.gds'),('reference','nand.sp')]:
    shutil.copyfile(assembly[key]['path'], inputs/name)
argv = [arg.replace(str(pv.SOURCE.parent),str(work)) for arg in plan['pvArgv']]
argv = [assembly['master'] if arg=='sky130_fd_sc_hd__nand2_1_placement_replay' else arg for arg in argv]
pv.m.run(work,'pv',pv.affinity_argv(argv,args.cpu),150,16)
summary = json.loads((work/'pv-output/pv_summary.json').read_text())
if not summary['pass'] or summary['gds_hash'] != 'sha256:'+assembly['gds']['sha256'] or summary['source_netlist_hash'] != 'sha256:'+assembly['reference']['sha256']:
    raise ValueError('Independent PV failed or used different buffer inputs')
