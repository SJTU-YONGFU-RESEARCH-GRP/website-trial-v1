"""Prepare branch-locked route inputs; actual readback evidence remains mandatory."""
import hashlib,json
from pathlib import Path
import physical_route_policy_v3 as policy
PLAN=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/plan.json')
TINY=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tiny-orfs-route-capability-v4/request.json')
OUT=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/continuation-advance-pilot-v1/route-bases-v1')
def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
def main():
 plan=json.loads(PLAN.read_text());tiny=json.loads(TINY.read_text());env0=tiny['env'];root=Path(env0['SCRIPTS_DIR']);sources=[ref(p) for p in sorted(root.rglob('*')) if p.is_file()]
 if OUT.exists():raise FileExistsError(OUT)
 entries={};locks={}
 for branch in ('reference','treatment'):
  b=plan['branches'][branch];restore=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/continuation-advance-pilot-v1')/(branch+'-route-restore-v2/report.json')
  report=json.loads(restore.read_text());ref(restore)
  for stage in ('global','detail'):
   work=OUT/(branch+'-'+stage+'-advance');native=work/'prepared/native'
   env=dict(env0,DESIGN_NAME='ibex_top',PATH='/usr/bin:/bin',HOME='/home/duhaochen',LIB_FILES=b['library']['path'],SC_LEF=b['lefs'][0]['path'],RESULTS_DIR=str(native/'results'),REPORTS_DIR=str(native/'reports'))
   lock={'schema':'acg.physical-route-env-lock.v1','environment':env,'sourceFiles':sources,'threads':1,'antennaRepair':'disabled-report-only','eligibleForFlow':False};policy.validate(lock);locks[(branch,stage)]=lock
   route=root/('global_route.tcl' if stage=='global' else 'detail_route.tcl')
   obj={'schema':'acg.physical-route-preparation-input.v1','branch':branch,'stage':stage,'timeoutSeconds':1200,'openroad':plan['openroad'],'routeSource':ref(route),'liberty':b['library'],'restore':report,'additionalLefs':b['additionalLefs'],'selectedBuffer':b['roles']['cts_buffer'][0],'environmentLock':lock,'extraBindings':[ref(PLAN),ref(TINY),ref(restore)]}
   entries[branch+'-'+stage]=obj
 for stage in ('global','detail'):policy.compare(locks[('reference',stage)],locks[('treatment',stage)])
 OUT.mkdir(parents=True)
 refs={}
 for name,obj in entries.items():
  p=OUT/(name+'.json');p.write_text(json.dumps(obj,sort_keys=True,indent=2)+'\n');refs[name]=ref(p)
 index={'schema':'acg.physical-route-bases.v1','bases':refs,'tapReplayPlan':ref(PLAN),'tinyCapabilityRequest':ref(TINY),'capabilityScope':'tiny fixture only','nativeExecuted':False,'eligibleForFlow':False,'eligibleForPpa':False}
 p=OUT/'index.json';p.write_text(json.dumps(index,sort_keys=True,indent=2)+'\n');print(json.dumps(ref(p)))
if __name__=='__main__':main()
