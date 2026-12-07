#!/usr/bin/env python3
"""Independent bounded open-PDK PV for the M02 7T latch, no signoff assertion."""
import argparse,fcntl,hashlib,importlib.util,json,os,shutil,signal,subprocess,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("latch7",HERE/"m02_7t_latch_assembly_v1.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
SOURCE=Path("/home/duhaochen/dtco-m2-inputs/m02-7t-nand-repair-20261129-v1/plan.json")
SOURCE_SHA="50b23af915fc07eb1fec10b1caacae1549337178cfe065c03c644e4171b5d586"
def affinity_argv(argv,cpu):
 driver='/src/proj/autocellgen-MR/scripts/pv/run_pv.py';i=argv.index(driver)
 bootstrap='import os,sys;os.sched_setaffinity(0,{'+str(cpu)+'});os.execv(sys.executable,[sys.executable]+sys.argv[1:])'
 return argv[:i]+['-c',bootstrap]+argv[i:]
def main():
 a=argparse.ArgumentParser(description=__doc__);a.add_argument("--work",required=True);a.add_argument("--cpu",type=int,default=41);args=a.parse_args()
 work=Path(args.work).resolve();m.checked_work(work)
 if m.sha(SOURCE)!=SOURCE_SHA:raise ValueError("PV closure source-plan drift")
 source=json.loads(SOURCE.read_text());m.check_refs(source["refs"])
 audit=json.loads((work/"merge-audit.json").read_text())
 if not audit["pass"] or audit["mosCount"]!=18 or audit["candidateSha256"]!=m.sha(work/"candidate.gds"):raise ValueError("unbound latch geometry")
 if args.cpu not in os.sched_getaffinity(0):raise ValueError("CPU not available")
 os.sched_setaffinity(0,{args.cpu})
 lock=open('/tmp/acg-m02-7t-cpu'+str(args.cpu)+'.lock','a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,m.stop)
 inputs=work/"pv-inputs";output=work/"pv-output";inputs.mkdir();output.mkdir()
 shutil.copyfile(work/"candidate.gds",inputs/"nand.gds");shutil.copyfile(work/"reference.sp",inputs/"nand.sp")
 old=str(SOURCE.parent);argv=[s.replace(old,str(work)) for s in source["pvArgv"]]
 argv=[m.CELL if s=="sky130_fd_sc_hd__nand2_1_placement_replay" else s for s in argv]
 argv=affinity_argv(argv,args.cpu)
 cid=work/"container.id";status="TOOL_ERROR";error=None;cleanup=None
 m.put(work/"pv-plan.json",{"schemaVersion":"acg.m02.7t-latch.pv-plan.v1","argv":argv,"cpu":args.cpu,"wallLimitSeconds":150,
  "sourcePlan":m.ref(SOURCE),"wrapper":m.ref(Path(__file__)),"candidate":m.ref(inputs/"nand.gds"),"reference":m.ref(inputs/"nand.sp"),
  "scope":"Independent public SKY130 MR+FEOL and strict named-pin full LVS; selected public deck coverage only; no foundry signoff."})
 try:
  try:m.run(work,"pv",argv,150,16)
  except RuntimeError as exc:error=str(exc)
 finally:
  if cid.exists():
   ident=cid.read_text().strip()
   if len(ident)==64 and all(c in "0123456789abcdef" for c in ident):
    cmd=argv[:argv.index("run")]+["rm","--force",ident]
    p=subprocess.run(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=15)
    cleanup={"argv":cmd,"exitCode":p.returncode,"output":p.stdout}
    m.put(work/"pv-container-cleanup.json",cleanup)
 v=json.loads((output/"pv_summary.json").read_text()) if (output/"pv_summary.json").exists() else None
 if v:
  expected="sha256:"+m.sha(inputs/"nand.gds")
  if v.get("gds_hash")!=expected:raise ValueError("PV summary GDS mismatch")
  if v.get("source_netlist_hash")!="sha256:"+m.sha(inputs/"nand.sp"):raise ValueError("PV reference mismatch")
  if v.get("pass") is True and not error:status="PASS"
  elif v.get("overall_status")=="FAIL":status="FAIL"
  else:status=v.get("overall_status","TOOL_ERROR")
 m.check_refs(source["refs"]);m.checked_work(work)
 reports={str(p.relative_to(work)):m.sha(p) for p in output.rglob("*") if p.is_file()}
 m.put(work/"pv-receipt.json",{"schemaVersion":"acg.m02.7t-latch.pv.v1","status":status,"error":error,
  "sourcePlan":m.ref(SOURCE),"candidate":m.ref(work/"candidate.gds"),"reference":m.ref(work/"reference.sp"),
  "pvSummary":m.ref(output/"pv_summary.json") if v else None,"reports":reports,
  "namedPorts":v.get("lvs",{}).get("named_ports") if v else None,"pinBindings":v.get("lvs",{}).get("pin_bindings") if v else None,
  "independentOpenPdkOnly":True,"characterization":"NOT_CHECKED","rowAbutment":"NOT_CHECKED","foundrySignoff":"NOT_CHECKED",
  "scope":"Public MR+FEOL and full LVS, exact pin bindings. FEOL deck contains preexisting commented rules; no universal tap-rule coverage claim."})
 print(status)
 return 0 if status=="PASS" else 1
if __name__=="__main__":sys.exit(main())
