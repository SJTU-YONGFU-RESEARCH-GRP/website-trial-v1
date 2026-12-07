"""Build a fresh route request from authenticated predecessor and locked sources."""
import argparse,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha
import paired_reconnect_provenance_v7 as pg
import physical_route_runner_v4 as route
import physical_route_compile_v4 as compiler
import physical_route_policy_v2 as policy
import physical_continuation_closure_v1 as closure

HERE=Path(__file__).resolve().parent
SUP=Path('/home/duhaochen/dtco-m2-inputs/research-pdn-fixture-v1/supervisor.py')
def ref(p):
 p=Path(p).resolve();return {'path':str(p),'sha256':sha(p)}
def prepare(config_ref,work):
 c=json.loads(checked(config_ref).read_text());stage=c.get('stage');branch=c.get('branch')
 if c.get('schema')!='acg.physical-route-preparation-input.v1' or stage not in ('global','detail') or branch not in ('reference','treatment'):raise ValueError('invalid route preparation')
 if stage=='global':
  auth=pg.validate_authenticated_split(**c['splitEvidence']);checkpoint=auth['split']['candidate']
  if auth['split']['branch']!=branch:raise ValueError('wrong split predecessor branch')
 else:
  auth=route.verify(**c['previous']);checkpoint=auth['candidate']
  if auth['stage']!='global' or auth['branch']!=branch:raise ValueError('wrong global predecessor')
 checked(checkpoint);checked(c['routeSource']);checked(c['liberty']);checked(c['restore']['script'])
 for x in c['additionalLefs']:checked(x)
 tool=checked(c['openroad']);root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute work required')
 env=policy.validate(c['environmentLock']);native=root/'native'
 if env.get('RESULTS_DIR')!=str(native/'results') or env.get('REPORTS_DIR')!=str(native/'reports'):raise ValueError('locked output mismatch')
 root.mkdir(parents=True)
 action=compiler.prepare(checkpoint,c['routeSource'],c['restore'],stage,root/'action.tcl',additional_lefs=c['additionalLefs'],liberty=c['liberty'],buffer=c['selectedBuffer'])['action']
 platform=Path(env['PLATFORM_DIR']);platform_files=[ref(p) for p in sorted(platform.rglob('*')) if p.is_file()]
 bindings=closure.closure([HERE/'physical_route_runner_v4.py'])
 paths=[SUP,tool,checked(config_ref),checked(checkpoint),checked(action),checked(c['routeSource']),checked(c['liberty']),checked(c['restore']['script'])]+[checked(x) for x in c['additionalLefs']+platform_files+c['environmentLock']['sourceFiles']]
 for r in c.get('extraBindings',[]):paths.append(checked(r))
 for p in paths:bindings[str(p.resolve())]=sha(p)
 q={'schema':'acg.physical-route-request.v1','branch':branch,'stage':stage,'eligibleForFlow':False,'eligibleForPpa':False,'timeoutSeconds':c['timeoutSeconds'],'openroad':str(tool),'checkpoint':checkpoint,'action':action,'routeSource':c['routeSource'],'liberty':c['liberty'],'restore':c['restore'],'additionalLefs':c['additionalLefs'],'selectedBuffer':c['selectedBuffer'],'environmentLock':c['environmentLock'],'nativeOutput':str(native),'platformFiles':platform_files,'bindings':dict(sorted(bindings.items()))}
 if stage=='global':q['splitEvidence']=c['splitEvidence']
 else:
  for src,dst in [('request_ref','previousRequest'),('execution_ref','previousExecution'),('invocation_ref','previousInvocation'),('result_ref','previousResult')]:q[dst]=c['previous'][src]
 # Full producer check is deliberately run before a runnable request is written.
 route.check(q)
 request=root/'request.json';request.write_text(json.dumps(q,sort_keys=True,indent=2)+'\n')
 return {'schema':'acg.physical-route-prepared.v1','request':ref(request),'config':config_ref,'checkpoint':checkpoint,'eligibleForFlow':False,'eligibleForPpa':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('--config',required=True);p.add_argument('--work',required=True);a=p.parse_args()
 print(json.dumps(prepare(ref(a.config),a.work),sort_keys=True))
if __name__=='__main__':main()
