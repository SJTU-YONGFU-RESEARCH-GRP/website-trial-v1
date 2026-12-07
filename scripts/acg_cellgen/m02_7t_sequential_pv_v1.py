#!/usr/bin/env python3
"""Independent bounded public SKY130 PV for prepared 7T latch/reset/set assemblies."""
import argparse,fcntl,json,os,shutil,signal,subprocess
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import m02_7t_latch_pv_v1 as binding
import m02_7t_sequential_assembly_v1 as assembly

def run(w,cpu):
 assembly.checked(w);plan=json.loads((w/'plan.json').read_text());audit=json.loads((w/'merge-audit.json').read_text())
 if not audit['pass'] or audit['candidateSha256']!=a.sha(w/'candidate.gds') or audit['mosCount']!=plan['mosCount']:raise ValueError('geometry audit mismatch')
 if plan['rowHeightNm']!=2100 or plan['kind'] not in ('latch','dff-reset','dff-set'):raise ValueError('7T assembly required')
 a.check_refs({str(binding.SOURCE):binding.SOURCE_SHA});source=json.loads(binding.SOURCE.read_text());a.check_refs(source['refs'])
 refs={str(p):a.sha(p) for p in (Path(__file__),Path(binding.__file__),Path(assembly.__file__),w/'candidate.gds',w/'reference.sp',w/'merge-audit.json',w/'plan.json')}
 inputs=w/'pv-inputs';output=w/'pv-output';inputs.mkdir();output.mkdir()
 shutil.copyfile(w/'candidate.gds',inputs/'nand.gds');shutil.copyfile(w/'reference.sp',inputs/'nand.sp')
 argv=[s.replace(str(binding.SOURCE.parent),str(w)) for s in source['pvArgv']]
 argv=[plan['cell'] if s=='sky130_fd_sc_hd__nand2_1_placement_replay' else s for s in argv]
 argv=binding.affinity_argv(argv,cpu)
 a.put(w/'pv-plan.json',{'schemaVersion':'acg.m02.7t-sequential.pv-plan.v1','argv':argv,'cpu':cpu,'wallLimitSeconds':150,'sourcePlan':a.ref(binding.SOURCE),'inputs':refs,
 'scope':'Independent pinned public MR/FEOL and full strict named-pin LVS. No foundry signoff or characterization.'})
 status='TOOL_ERROR';error=None;cleanup=None;v=None
 try:
  try:a.run(w,'pv',argv,150,16)
  except RuntimeError as e:error=str(e)
 finally:
  cid=w/'container.id'
  if cid.exists():
   ident=cid.read_text().strip()
   if len(ident)==64 and all(c in '0123456789abcdef' for c in ident):
    cmd=argv[:argv.index('run')]+['rm','--force',ident]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=15);cleanup={'argv':cmd,'exitCode':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
    a.put(w/'pv-cleanup.json',cleanup)
 if (output/'pv_summary.json').exists():
  v=json.loads((output/'pv_summary.json').read_text())
  if v.get('gds_hash')!='sha256:'+a.sha(inputs/'nand.gds') or v.get('source_netlist_hash')!='sha256:'+a.sha(inputs/'nand.sp'):raise ValueError('PV input hash mismatch')
  if v.get('pass') is True and not error:status='PASS'
  elif v.get('overall_status')=='FAIL':status='FAIL'
 a.check_refs(refs);a.check_refs(source['refs']);assembly.checked(w)
 a.put(w/'pv-receipt.json',{'schemaVersion':'acg.m02.7t-sequential.pv.v1','status':status,'error':error,'kind':plan['kind'],'cell':plan['cell'],'inputs':refs,
 'candidate':a.ref(w/'candidate.gds'),'reference':a.ref(w/'reference.sp'),'sourcePlan':a.ref(binding.SOURCE),
 'summary':a.ref(output/'pv_summary.json') if v else None,'reports':{str(p.relative_to(w)):a.sha(p) for p in output.rglob('*') if p.is_file()},
 'rowHeightNm':2100,'sourceMosCount':plan['mosCount'],'independentPublicDecksOnly':True,'characterization':'NOT_CHECKED','rowAbutment':'NOT_CHECKED','foundrySignoff':'NOT_CHECKED'})
 print(status)
 if status!='PASS':raise RuntimeError(status+': '+str(error))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('CPU outside affinity')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);run(Path(v.work).resolve(),v.cpu)
if __name__=='__main__':main()
