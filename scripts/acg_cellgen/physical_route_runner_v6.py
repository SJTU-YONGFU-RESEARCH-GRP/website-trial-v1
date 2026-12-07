"""One source-bound diagnostic ORFS route stage, never flow/PPA authorization.

Fresh replay/reconnect/strict split PG must authenticate before global route;
detailed route must consume this runner's verified global-stage checkpoint.
"""
import json, os, sys, tempfile, shlex
import physical_continuation_closure_v1 as helper_closure
from pathlib import Path
sys.path.insert(0,'/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1')
from supervisor import run
from paired_split_pdn_handoff_v2 import checked, sha
import paired_reconnect_provenance_v9 as provenance
import physical_route_policy_v3 as policy
import physical_route_compile_v4 as compile_action
import physical_continuation_replay_sdc_v3 as sdc
import common_eda_units_v1 as units

SCHEMA='acg.physical-route-request.v1'

def file_ref(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':sha(p)}

def check_branch_inputs(q,env,branch_plan):
 if (q['liberty']!=branch_plan['library'] or q['additionalLefs']!=branch_plan['additionalLefs'] or q['selectedBuffer']!=branch_plan['roles']['cts_buffer'][0] or env.get('LIB_FILES')!=branch_plan['library']['path'] or env.get('SC_LEF')!=branch_plan['lefs'][0]['path']):raise ValueError('route library or buffer differs from authenticated replay')

def check(q, seen=None):
 if q.get('schema')!=SCHEMA or q.get('eligibleForFlow') is not False or q.get('eligibleForPpa') is not False:raise ValueError('invalid diagnostic route request')
 if q.get('stage') not in ('global','detail') or q.get('branch') not in ('reference','treatment') or type(q.get('timeoutSeconds')) is not int or not 1<=q['timeoutSeconds']<=1200:raise ValueError('invalid stage/branch/budget')
 env=policy.validate(q['environmentLock']); bindings=q['bindings']
 if not isinstance(bindings,dict) or not bindings:raise ValueError('missing bindings')
 helper_closure.require(bindings,[__file__])
 for p,h in bindings.items():
  if not Path(p).is_absolute() or sha(p)!=h:raise ValueError('changed bound input '+p)
 required=[__file__,policy.__file__,compile_action.__file__,sdc.__file__,units.__file__,str(Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')),q['openroad'],q['checkpoint']['path'],q['action']['path'],q['routeSource']['path'],q['liberty']['path'],q['restore']['script']['path']]+[r['path'] for r in q['additionalLefs']]
 if any(bindings.get(str(Path(p).resolve()))!=sha(p) for p in required):raise ValueError('incomplete executable/action closure')
 # Absolute file paths referenced by the locked environment must themselves
 # be pinned; script and platform trees are checked separately below.
 for value in env.values():
  try: tokens=shlex.split(value)
  except ValueError: raise ValueError('malformed locked environment')
  for token in tokens:
   p=Path(token)
   if p.is_absolute() and p.is_file() and bindings.get(str(p.resolve()))!=sha(p):raise ValueError('unbound environment file '+str(p))
 platform=Path(env.get('PLATFORM_DIR',''))
 refs=q.get('platformFiles')
 if not platform.is_absolute() or not platform.is_dir() or not isinstance(refs,list) or any(p.is_symlink() for p in platform.rglob('*')):raise ValueError('missing physical platform closure')
 platform_paths={str(p.resolve()) for p in platform.rglob('*') if p.is_file()}
 if {str(checked(r)) for r in refs}!=platform_paths:raise ValueError('incomplete physical platform closure')
 for r in refs+q['environmentLock']['sourceFiles']:
  if bindings.get(r['path'])!=r['sha256']:raise ValueError('unbound source/platform file')
 if not env.get('PATH') or not env.get('HOME') or env.get('LC_ALL')!='C':raise ValueError('incomplete isolated environment')
 checked(q['checkpoint']); checked(q['action']); checked(q['routeSource']); checked(q['liberty'])
 for r in q['additionalLefs']:checked(r)
 if q['stage']=='global':
  auth=provenance.validate_authenticated_split(**q['splitEvidence'])
  if auth['split']['candidate']!=q['checkpoint']:raise ValueError('global input is not authenticated split-PG candidate')
 else:
  prev=verify(q['previousRequest'],q['previousExecution'],q['previousInvocation'],q['previousResult'],seen)
  if prev['stage']!='global' or prev['branch']!=q['branch'] or prev['candidate']!=q['checkpoint']:raise ValueError('detail input not authenticated global output')
 # Route inputs must remain those from the authenticated actual replay branch.
 global_q=q if q['stage']=='global' else json.loads(checked(q['previousRequest']).read_text())
 replay=global_q['splitEvidence']['cts']
 branch_plan=json.loads(checked(replay['plan']).read_text())['branches'][q['branch']]
 check_branch_inputs(q,env,branch_plan)
 with tempfile.TemporaryDirectory() as t:
  made=compile_action.prepare(q['checkpoint'],q['routeSource'],q['restore'],q['stage'],Path(t)/'expected.tcl',additional_lefs=q['additionalLefs'],liberty=q['liberty'],buffer=q['selectedBuffer'])
  if checked(made['action']).read_bytes()!=checked(q['action']).read_bytes():raise ValueError('route action differs from bound inputs')
 out=Path(q['nativeOutput'])
 if not out.is_absolute() or env.get('RESULTS_DIR')!=str(out/'results') or env.get('REPORTS_DIR')!=str(out/'reports'):raise ValueError('output environment differs')
 return env

def allocation(a,req_ref,q,output,affinity):
 if (a.get('schemaVersion')!='acg.scheduler.allocation.v1' or a.get('operation')!='physical-diagnostic-route' or a.get('plan')!=req_ref or a.get('executionOutput')!=output or a.get('nativeOutput')!=q['nativeOutput'] or a.get('threads')!=1 or type(a.get('cpu')) is not int or set(affinity)!={a['cpu']} or a.get('nativeWallSeconds')!=q['timeoutSeconds'] or a.get('wallSeconds')!=q['timeoutSeconds']+4 or a.get('noRetry') is not True):raise ValueError('route lease/affinity mismatch')

def validate_outputs(result,q,result_ref):
 candidate=result.get('candidate');checked(candidate)
 expected=Path(q['nativeOutput'])/'results'/('5_1_grt.odb' if q['stage']=='global' else '5_2_route.odb')
 if Path(result_ref['path'])!=Path(q['nativeOutput'])/'result.json' or result.get('schema')!='acg.physical-route-result.v1' or result.get('stage')!=q['stage'] or result.get('branch')!=q['branch'] or result.get('input')!=q['checkpoint'] or candidate['path']!=str(expected) or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False:raise ValueError('route output provenance mismatch')
 if q['stage']=='detail':
  antenna=result.get('antennaReport');checked(antenna)
  if antenna['path']!=str(Path(q['nativeOutput'])/'reports'/'drt_antennas.log'):raise ValueError('detail antenna report mismatch')

def verify(request_ref,execution_ref,invocation_ref,result_ref,seen=None):
 seen=set() if seen is None else seen
 if request_ref['sha256'] in seen:raise ValueError('route provenance cycle')
 seen.add(request_ref['sha256'])
 q=json.loads(checked(request_ref).read_text());check(q,seen)
 execution=json.loads(checked(execution_ref).read_text());inv=json.loads(checked(invocation_ref).read_text());result=json.loads(checked(result_ref).read_text())
 p=execution.get('process',{});out=Path(execution_ref['path']).parent
 if execution.get('log')!=file_ref(out/'native.log') or execution.get('processRef')!=file_ref(out/'process.json'):raise ValueError('route log/process hash mismatch')
 if (Path(invocation_ref['path'])!=out/'invocation.json' or Path(execution_ref['path'])!=out/'result.json' or json.loads((out/'process.json').read_text())!=p or execution.get('status')!='PASS' or execution.get('eligibleForFlow') is not False or execution.get('revalidationErrors')!=[] or p.get('status')!='COMPLETED' or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or inv.get('request')!=request_ref or inv.get('argv')!=[q['openroad'],'-no_init','-exit','-threads','1',q['action']['path']]):raise ValueError('route process/command not authenticated')
 allocation(json.loads(checked(inv['lease']).read_text()),request_ref,q,str(out),inv.get('affinity',[]))
 if execution.get('eligibleForPpa') is not False:raise ValueError('route PPA eligibility mismatch')
 if execution.get('schema')!='acg.physical-route-execution.v1':raise ValueError('bad route execution schema')
 log=(out/'native.log').read_text();sdc.verify(log,q['restore'])
 units.record(log,'ACG_STAGE_FINAL_UNITS',units.SCALES);units.record(log,'ACG_STAGE_FINAL_ROUNDTRIP',[1.]*8);units.record(log,'ACG_STAGE_FINAL_RC',units.WIRE_RC)
 if 'ACG_ROUTE_BUFFER_READY 1 0' not in log:raise ValueError('buffer classification missing')
 validate_outputs(result,q,result_ref)
 return result

def main(path,expected,lease,lease_sha,output):
 req={'path':path,'sha256':expected};checked(req);checked({'path':lease,'sha256':lease_sha})
 q=json.loads(Path(path).read_text());env=check(q)
 allocation(json.loads(Path(lease).read_text()),req,q,output,os.sched_getaffinity(0))
 out=Path(output);native=Path(q['nativeOutput'])
 if not out.is_absolute() or out.exists() or native.exists():raise ValueError('fresh absolute outputs required')
 out.mkdir(parents=True);(native/'results').mkdir(parents=True);(native/'reports').mkdir()
 argv=[q['openroad'],'-no_init','-exit','-threads','1',q['action']['path']]
 (out/'invocation.json').write_text(json.dumps({'request':req,'lease':{'path':lease,'sha256':lease_sha},'argv':argv,'affinity':sorted(os.sched_getaffinity(0))},indent=2)+'\n')
 proc=run(argv,out/'native.log',out/'process.json',q['timeoutSeconds'],env);errors=[];result=None
 try:
  check(q);checked(req);checked({'path':lease,'sha256':lease_sha})
  if proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True:raise ValueError('native route failed')
  log=(out/'native.log').read_text();sdc.verify(log,q['restore'])
  units.record(log,'ACG_STAGE_FINAL_UNITS',units.SCALES);units.record(log,'ACG_STAGE_FINAL_ROUNDTRIP',[1.]*8);units.record(log,'ACG_STAGE_FINAL_RC',units.WIRE_RC)
  if 'ACG_ROUTE_BUFFER_READY 1 0' not in log:raise ValueError('buffer classification missing')
  candidate=native/'results'/('5_1_grt.odb' if q['stage']=='global' else '5_2_route.odb')
  if not candidate.is_file():raise ValueError('route output missing')
  report=native/'reports'/'drt_antennas.log'
  if q['stage']=='detail' and not report.is_file():raise ValueError('antenna report missing')
  result={'schema':'acg.physical-route-result.v1','stage':q['stage'],'branch':q['branch'],'input':q['checkpoint'],'candidate':file_ref(candidate),'antennaReport':file_ref(report) if report.is_file() else None,'eligibleForFlow':False,'eligibleForPpa':False}
  (native/'result.json').write_text(json.dumps(result,indent=2)+'\n')
 except Exception as e:errors.append(repr(e))
 (out/'result.json').write_text(json.dumps({'schema':'acg.physical-route-execution.v1','status':'PASS' if not errors else 'FAIL','eligibleForFlow':False,'eligibleForPpa':False,'process':proc,'processRef':file_ref(out/'process.json'),'log':file_ref(out/'native.log'),'revalidationErrors':errors},indent=2)+'\n')
 return int(bool(errors))
if __name__=='__main__':sys.exit(main(*sys.argv[1:]))
