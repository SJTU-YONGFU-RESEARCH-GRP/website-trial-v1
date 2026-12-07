#!/usr/bin/env python3
"""Bounded frozen independent public PV for an exact assembled M02 7T reset/set DFF."""
import argparse,fcntl,json,os,shutil,signal,subprocess
from pathlib import Path
import m02_7t_latch_assembly_v1 as a
import m02_7t_latch_pv_v1 as binding

def run(w,cpu):
 assembly=json.loads((w/'assembly-receipt.json').read_text())
 if assembly['status']!='ASSEMBLED_NOT_PV' or not assembly['exactCandidateGeometryUnion']:raise ValueError('exact assembly required')
 a.check_refs(assembly['inputs']);row={'topcell':assembly['topcell'],'candidateSha256':assembly['candidateSha256'],'referenceSha256':assembly['referenceSha256'],'sourceGds':str(w/'assembly-receipt.json'),'sourceSha256':a.sha(w/'assembly-receipt.json')}
 if row['candidateSha256']!=a.sha(w/'candidate.gds') or row['referenceSha256']!=a.sha(w/'reference.sp'):raise ValueError('assembly hash drift')
 a.check_refs({str(binding.SOURCE):binding.SOURCE_SHA});source=json.loads(binding.SOURCE.read_text());a.check_refs(source['refs'])
 refs={str(p):a.sha(p) for p in (Path(__file__),Path(binding.__file__),w/'assembly-receipt.json',w/'candidate.gds',w/'reference.sp')}
 refs[row['sourceGds']]=row['sourceSha256'];a.check_refs(refs)
 inputs=w/'pv-inputs';output=w/'pv-output';inputs.mkdir();output.mkdir();shutil.copyfile(w/'candidate.gds',inputs/'nand.gds');shutil.copyfile(w/'reference.sp',inputs/'nand.sp')
 argv=[x.replace(str(binding.SOURCE.parent),str(w)) for x in source['pvArgv']];argv=[row['topcell'] if x=='sky130_fd_sc_hd__nand2_1_placement_replay' else x for x in argv];argv=binding.affinity_argv(argv,cpu)
 a.put(w/'pv-plan.json',{'schemaVersion':'acg.m02.7t-segmented.pv-plan.v1','argv':argv,'cpu':cpu,'wallLimitSeconds':150,'inputs':refs,'sourcePlan':a.ref(binding.SOURCE)});error=None;status='TOOL_ERROR';v=None
 try:
  try:a.run(w,'pv',argv,150,16)
  except RuntimeError as e:error=str(e)
 finally:
  cid=w/'container.id'
  if cid.exists():
   ident=cid.read_text().strip()
   if len(ident)==64 and all(c in '0123456789abcdef' for c in ident):
    cmd=argv[:argv.index('run')]+['rm','--force',ident];p=subprocess.run(cmd,capture_output=True,text=True,timeout=15);a.put(w/'pv-cleanup.json',{'argv':cmd,'exitCode':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
 if (output/'pv_summary.json').exists():
  v=json.loads((output/'pv_summary.json').read_text())
  if v.get('gds_hash')!='sha256:'+a.sha(inputs/'nand.gds') or v.get('source_netlist_hash')!='sha256:'+a.sha(inputs/'nand.sp'):raise ValueError('PV binding mismatch')
  if v.get('pass') is True and not error:status='PASS'
  elif v.get('overall_status')=='FAIL':status='FAIL'
 a.check_refs(refs);a.check_refs(source['refs']);a.put(w/'pv-receipt.json',{'schemaVersion':'acg.m02.7t-segmented.pv.v2','status':status,'error':error,'inputs':refs,'summary':a.ref(output/'pv_summary.json') if v else None,'reports':{str(p.relative_to(w)):a.sha(p) for p in output.rglob('*') if p.is_file()},'scope':'Selected pinned public MR/FEOL and strict named-port full LVS; Actual explicitly routed70MOS reset/set DFF; RC/function/characterization NOT_CHECKED; no foundry admission.'});print(status)
 if status!='PASS':raise RuntimeError(status+': '+str(error))

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',required=True);p.add_argument('--cpu',type=int,default=41);v=p.parse_args();w=Path(v.work).resolve()
 if v.cpu not in os.sched_getaffinity(0):raise ValueError('unsupported card/CPU')
 os.sched_setaffinity(0,{v.cpu})
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,a.stop)
 with open('/tmp/acg-m02-7t-cpu'+str(v.cpu)+'.lock','a') as f:
  fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB);run(w,v.cpu)
if __name__=='__main__':main()
