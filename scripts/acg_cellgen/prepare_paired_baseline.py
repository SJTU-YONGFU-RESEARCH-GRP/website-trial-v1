#!/usr/bin/env python3
"""Materialize one observed official baseline diagnostic; never qualifies a pair."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4')
INVENTORY='d273c712a9cad18091f700c9872b11fc75f5d02e7dc815f076c848fca9a6f104'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'dtco'))
from scan_ibex_inputs import audit
from scan_ibex import verify_resolved_make
from verify_paired_baseline import verify as verify_closure

def ref(p):
 p=Path(p).resolve(strict=True)
 h=hashlib.sha256()
 with p.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
 return {'path':str(p),'sha256':h.hexdigest()}

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
 verify_closure(INVENTORY)
 inventory=json.loads((ROOT/'inventory.json').read_text());flow=ROOT/'flow';platform=flow/'platforms/sky130hd'
 lib=ref(platform/'lib/sky130_fd_sc_hd__tt_025C_1v80.lib');lef=ref(platform/'lef/sky130_fd_sc_hd_merged.lef');gds=ref(platform/'gds/sky130_fd_sc_hd.gds')
 values={k:[lib['path']] for k in ('BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES','LIB_FILES')}
 values.update(SC_LEF=[lef['path']],GDS_FILES=[gds['path']],DFF_LIB_FILE=[],ADDITIONAL_LIBS=[],ADDITIONAL_LEFS=[],ADDITIONAL_GDS=[])
 closure={'customLibertyFiles':[lib],'customLefFiles':[lef],'customGdsFiles':[gds],'klayout':ref('/usr/bin/klayout'),
  'supportMasters':['sky130_fd_sc_hd__dfsbp_2','sky130_fd_sc_hd__fill_1','sky130_fd_sc_hd__fill_2','sky130_fd_sc_hd__fill_4','sky130_fd_sc_hd__fill_8','sky130_fd_sc_hd__tapvpwrvgnd_1'],
  'stockAreaDiscrepancies':[{'cell':'sky130_fd_sc_hd__dfsbp_2','libertyAreaUm2':'30.0152','lefAreaUm2':'30.0288','reason':'Published official stock Liberty and LEF differ for this support cell','libertySha256':lib['sha256'],'lefSha256':lef['sha256']}], 'resolvedConfig':values}
 audit_result=audit(closure)
 paths={'DESIGN_CONFIG':ROOT/'inputs/config.mk','RCX_RULES':platform/'rcx_patterns.rules','SDC_FILE':ROOT/'inputs/baseline.sdc',
        'OPENROAD_EXE':ROOT/'tools/openroad/bin/openroad','YOSYS_EXE':ROOT/'tools/yosys/bin/yosys'}
 frozen={key:ref(value) for key,value in paths.items()}
 variables={key:item['path'] for key,item in frozen.items()}
 variables.update({k:' '.join(v) for k,v in values.items()})
 variables.update(NUM_CORES='8',PWR_NETS_VOLTAGES='VDD 1.8',GND_NETS_VOLTAGES='VSS 0.0',KLAYOUT_EXE='/usr/bin/klayout',SKIP_DETAILED_ROUTE='0')
 output=Path(args.output);output.mkdir(mode=0o700,parents=False,exist_ok=False)
 resolved=verify_resolved_make('/usr/bin/make',flow,variables,closure,output/'resolved.mk')
 variables.pop('SKIP_DETAILED_ROUTE')
 flow_inventory={key[5:]:item['sha256'] for key,item in inventory['files'].items() if key.startswith('flow/')}
 plan={'schemaVersion':'acg.official-baseline-observation.v1','inventorySha256':INVENTORY,'referenceLibertySha256':lib['sha256'],'referenceLefSha256':lef['sha256'],'commonGdsSha256':gds['sha256'],'sdcSha256':frozen['SDC_FILE']['sha256'],'scope':'official-only diagnostic; not a qualified paired research comparison'}
 plan_hash=hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 request={'schemaVersion':'acg.paired-ibex-native.v1','branch':'reference','planSha256':plan_hash,'timeoutSeconds':7100,
  'observedBaselineInventorySha256':INVENTORY,'observedHelpers':[ref('/home/duhaochen/dtco-m2-inputs/paired-official-helpers-v2/'+n) for n in ('acg_cellgen/paired_ibex.py','acg_cellgen/verify_paired_baseline.py','dtco/scan_ibex.py','dtco/scan_ibex_inputs.py')],'activity':{'kind':'global','activity':0.1,'duty':0.5,'label':'baseline global activity'},'renderedSdc':frozen['SDC_FILE'],
  'pythonExecutable':ref('/usr/bin/python3.12'),'flowSource':str(flow),'flowInventory':flow_inventory,'makeExecutable':ref('/usr/bin/make'),
  'closureAudit':closure,'selectedLibertySha256':lib['sha256'],'selectedLefSha256':lef['sha256'],'commonGdsSha256':gds['sha256'],
  'makeVariables':variables,'frozenInputs':frozen,'platform':'sky130hd','designNickname':'ibex_m0_baseline','seed':0}
 verify_closure(INVENTORY)
 for name,value in [('plan.json',plan),('request.json',request),('resolved.json',resolved),('audit.json',audit_result)]:
  (output/name).write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')
 print(json.dumps({'status':'prepared-not-executed','planSha256':plan_hash,'request':ref(output/'request.json'),'inventorySha256':INVENTORY,'scope':plan['scope']}))
if __name__=='__main__':
 try:main()
 except Exception as e:print('Preparation failed: '+str(e),file=sys.stderr);sys.exit(1)
