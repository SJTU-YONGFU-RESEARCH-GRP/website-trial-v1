"""Prepare and execute an additive saved-AP detail request; no authorization implied."""
import json, os, sys
from pathlib import Path
import physical_route_runner_v6 as base
import saved_ap_detail_guard_v1 as guard
import saved_ap_detail_driver_v1 as driver
import checked_tcl_eval_v1 as checked_tcl
from paired_split_pdn_handoff_v2 import checked
from supervisor import run

SCHEMA='acg.saved-ap-detail-request.v1'
def ref(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':guard.sha(p)}
def read(r):return json.loads(checked(r).read_text())
def require(cond,msg):
 if not cond:raise ValueError(msg)

def prepare(base_ref,work,seconds):
 q=read(base_ref);base.check(q)
 require(q['stage']=='detail' and q['branch'] in ('reference','treatment'),'detail route required')
 require(type(seconds) is int and 60<=seconds<=14400,'invalid native budget')
 root=Path(work);require(root.is_absolute() and not root.exists(),'fresh absolute work required')
 native=Path(q['nativeOutput']);require(not native.exists(),'base native output already exists')
 # These are the exact sources loaded by the native Python driver.
 files=[Path(driver.__file__).resolve(),Path(guard.__file__).resolve(),Path(checked_tcl.__file__).resolve(),Path(__file__).resolve()]
 closure=[ref(p) for p in files]
 root.mkdir(parents=True)
 config={'schema':'acg.saved-ap-detail-driver.v1','action':q['action'],'checkpoint':q['checkpoint'],'closure':closure,'scratch':str(native/'saved-ap-gate')}
 cp=root/'driver.json';cp.write_text(json.dumps(config,indent=2)+'\n')
 request={'schema':SCHEMA,'baseRequest':base_ref,'driverConfig':ref(cp),'closure':closure,'branch':q['branch'],'checkpoint':q['checkpoint'],'nativeOutput':q['nativeOutput'],'timeoutSeconds':seconds,'eligibleForFlow':False,'eligibleForPpa':False}
 rp=root/'request.json';rp.write_text(json.dumps(request,indent=2)+'\n')
 return ref(rp)

def check(r):
 require(r.get('schema')==SCHEMA and r.get('eligibleForFlow') is False and r.get('eligibleForPpa') is False,'invalid request')
 q=read(r['baseRequest']);env=base.check(q)
 require(q['stage']=='detail' and q['branch']==r['branch'] and q['checkpoint']==r['checkpoint'] and q['nativeOutput']==r['nativeOutput'],'base identity mismatch')
 require(type(r['timeoutSeconds']) is int and 60<=r['timeoutSeconds']<=14400,'invalid budget')
 expected=[ref(p) for p in [driver.__file__,guard.__file__,checked_tcl.__file__,__file__]]
 require(r['closure']==expected,'driver closure changed')
 c=read(r['driverConfig']);expected_config={'schema':'acg.saved-ap-detail-driver.v1','action':q['action'],'checkpoint':q['checkpoint'],'closure':expected,'scratch':str(Path(q['nativeOutput'])/'saved-ap-gate')}
 require(c==expected_config,'driver configuration mismatch')
 return q,env

def allocation(a,req,r,output,affinity):
 require(a.get('schemaVersion')=='acg.scheduler.allocation.v1' and a.get('operation')=='physical-diagnostic-saved-ap-detail' and a.get('plan')==req and a.get('executionOutput')==output and a.get('nativeOutput')==r['nativeOutput'] and a.get('threads')==1 and type(a.get('cpu')) is int and set(affinity)=={a['cpu']} and a.get('nativeWallSeconds')==r['timeoutSeconds'] and a.get('wallSeconds')==r['timeoutSeconds']+4 and a.get('noRetry') is True,'lease mismatch')

def main(request_path,request_sha,lease_path,lease_sha,output):
 rr={'path':request_path,'sha256':request_sha};lr={'path':lease_path,'sha256':lease_sha}
 r=read(rr);q,env=check(r);allocation(read(lr),rr,r,output,os.sched_getaffinity(0))
 out=Path(output);native=Path(r['nativeOutput'])
 require(out.is_absolute() and not out.exists() and not native.exists(),'fresh outputs required')
 out.mkdir(parents=True);(native/'results').mkdir(parents=True);(native/'reports').mkdir()
 argv=[q['openroad'],'-no_init','-exit','-threads','1','-python',str(Path(driver.__file__).resolve()),r['driverConfig']['path']]
 (out/'invocation.json').write_text(json.dumps({'request':rr,'lease':lr,'argv':argv,'affinity':sorted(os.sched_getaffinity(0))},indent=2)+'\n')
 proc=run(argv,out/'native.log',out/'process.json',r['timeoutSeconds'],env);errors=[];result=None
 try:
  check(r);checked(rr);checked(lr)
  require(proc.get('status')=='COMPLETED' and proc.get('exitCode')==0 and proc.get('groupAbsent') is True,'native detail failed')
  log=(out/'native.log').read_text();base.sdc.verify(log,q['restore'])
  base.units.record(log,'ACG_STAGE_FINAL_UNITS',base.units.SCALES);base.units.record(log,'ACG_STAGE_FINAL_ROUNDTRIP',[1.]*8);base.units.record(log,'ACG_STAGE_FINAL_RC',base.units.WIRE_RC)
  require('ACG_ROUTE_BUFFER_READY 1 0' in log and 'ACG_SAVED_AP_GATE_V1 ' in log,'native guard evidence missing')
  gate=read(ref(native/'saved-ap-gate'/'gate.json'));require(gate['checkpoint']==q['checkpoint'] and gate['beforeSha256']==gate['afterSha256'],'saved AP gate mismatch');guard.validate(gate['counts'])
  candidate=native/'results'/'5_2_route.odb';antenna=native/'reports'/'drt_antennas.log'
  result={'schema':'acg.saved-ap-detail-result.v1','branch':r['branch'],'input':q['checkpoint'],'candidate':ref(candidate),'antennaReport':ref(antenna),'gate':ref(native/'saved-ap-gate'/'gate.json'),'eligibleForFlow':False,'eligibleForPpa':False}
  (native/'result.json').write_text(json.dumps(result,indent=2)+'\n')
 except Exception as e:errors.append(repr(e))
 (out/'result.json').write_text(json.dumps({'schema':'acg.saved-ap-detail-execution.v1','status':'PASS' if not errors else 'FAIL','process':proc,'processRef':ref(out/'process.json'),'log':ref(out/'native.log'),'revalidationErrors':errors,'eligibleForFlow':False,'eligibleForPpa':False},indent=2)+'\n')
 return int(bool(errors))
def verify(request_ref,execution_ref,invocation_ref,result_ref):
 r=read(request_ref);q,_=check(r);ex=read(execution_ref);inv=read(invocation_ref);result=read(result_ref)
 out=Path(execution_ref['path']).parent;native=Path(r['nativeOutput']);proc=ex.get('process',{})
 expected_argv=[q['openroad'],'-no_init','-exit','-threads','1','-python',str(Path(driver.__file__).resolve()),r['driverConfig']['path']]
 require(Path(invocation_ref['path'])==out/'invocation.json' and Path(execution_ref['path'])==out/'result.json' and Path(result_ref['path'])==native/'result.json','unexpected evidence paths')
 require(ex.get('schema')=='acg.saved-ap-detail-execution.v1' and ex.get('status')=='PASS' and ex.get('eligibleForFlow') is False and ex.get('eligibleForPpa') is False and ex.get('revalidationErrors')==[],'execution failed')
 require(ex.get('processRef')==ref(out/'process.json') and ex.get('log')==ref(out/'native.log') and read(ex['processRef'])==proc,'process/log evidence mismatch')
 require(proc.get('status')=='COMPLETED' and proc.get('exitCode')==0 and proc.get('groupAbsent') is True and inv.get('request')==request_ref and inv.get('argv')==expected_argv,'native identity mismatch')
 allocation(read(inv['lease']),request_ref,r,str(out),inv.get('affinity',[]))
 require(result.get('schema')=='acg.saved-ap-detail-result.v1' and result.get('branch')==r['branch'] and result.get('input')==q['checkpoint'] and result.get('eligibleForFlow') is False and result.get('eligibleForPpa') is False,'result mismatch')
 require(result['candidate']==ref(native/'results'/'5_2_route.odb') and result['antennaReport']==ref(native/'reports'/'drt_antennas.log') and result['gate']==ref(native/'saved-ap-gate'/'gate.json'),'output identity mismatch')
 gate=read(result['gate']);require(gate.get('schema')==guard.SCHEMA and gate.get('checkpoint')==q['checkpoint'] and gate.get('eligibleForFlow') is False,'invalid gate')
 require(gate.get('beforeSha256')==guard.sha(native/'saved-ap-gate'/'before.odb')==gate.get('afterSha256')==guard.sha(native/'saved-ap-gate'/'after.odb'),'changed guard snapshots');guard.validate(gate['counts'])
 log=(out/'native.log').read_text();base.sdc.verify(log,q['restore'])
 base.units.record(log,'ACG_STAGE_FINAL_UNITS',base.units.SCALES);base.units.record(log,'ACG_STAGE_FINAL_ROUNDTRIP',[1.]*8);base.units.record(log,'ACG_STAGE_FINAL_RC',base.units.WIRE_RC)
 require('ACG_ROUTE_BUFFER_READY 1 0' in log and 'ACG_SAVED_AP_GATE_V1 ' in log,'missing live gate')
 return result

if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
