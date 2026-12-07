"""Materialize one source-bound continuation request from actual predecessor evidence.

Preparation only. This entry point never allocates a CPU or invokes a native tool.
Each downstream builder independently authenticates its supplied predecessor.
"""
import argparse,copy,importlib,json
from pathlib import Path
from paired_split_pdn_handoff_v5 import checked,sha

# Builder-specific predecessor argument names are kept explicit: these are
# verified evidence tuples, not caller-supplied PASS flags.
STAGES={
 'reconnect':('physical_continuation_prepare_v5',None),
 'pdn-generation':('physical_continuation_pdn_prepare_v7',None),
 'pdn-readback':('pdn_landing_split_readback_prepare_v3',None),
 'route-global':('physical_route_prepare_v5','splitEvidence'),
 'route-detail':('physical_route_prepare_v5','previous'),
 'fill':('physical_fill_prepare_v5','detailEvidence'),
 'export':('postfill_export_prepare_v5','fillEvidence'),
 'merge':('postfill_merge_prepare_v5','exportEvidence'),
 'final-audit':('postfill_final_prepare_v5','mergeEvidence'),
}

def reference(path):
 p=Path(path).resolve();return {'path':str(p),'sha256':sha(p)}

def generation_evidence(evidence,branch):
 required={'generationRequest','generationExecution','generationInvocation','generationLease'}
 if set(evidence)!=required:raise ValueError('complete actual generation execution and lease required')
 reqref=evidence['generationRequest'];req=json.loads(checked(reqref).read_text())
 run=json.loads(checked(evidence['generationExecution']).read_text());inv=json.loads(checked(evidence['generationInvocation']).read_text());lease=json.loads(checked(evidence['generationLease']).read_text())
 proc=run.get('process',{})
 run_dir=Path(evidence['generationExecution']['path']).parent
 if (Path(evidence['generationExecution']['path']).name!='result.json' or Path(evidence['generationInvocation']['path'])!=run_dir/'invocation.json' or json.loads((run_dir/'process.json').read_text())!=proc):raise ValueError('generation process identity mismatch')
 if (run.get('schema')!='acg.placed-pdn-stage-execution.v1' or run.get('status')!='PASS' or run.get('eligibleForFlow') is not False or run.get('revalidationErrors')!=[] or proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True):raise ValueError('generation did not complete successfully')
 if inv.get('requestSha256')!=reqref['sha256'] or inv.get('leaseSha256')!=evidence['generationLease']['sha256']:raise ValueError('generation invocation binding mismatch')
 if inv.get('argv')!=[req.get('openroadExecutable'),'-exit','-threads','1','-python',req.get('stagePath')]:raise ValueError('generation invocation mismatch')
 if (lease.get('schemaVersion')!='acg.scheduler.allocation.v1' or lease.get('plan')!=reqref or lease.get('threads')!=1 or type(lease.get('cpu')) is not int or lease.get('nativeWallSeconds')!=1200 or lease.get('wallSeconds')!=1204 or lease.get('noRetry') is not True or lease.get('operation')!='tap-replay-pdn-generation' or lease.get('executionOutput')!=str(run_dir) or lease.get('nativeOutput')!=req.get('outputDir') or lease.get('geometryMutation') is not True or inv.get('affinity')!=[lease.get('cpu')]):raise ValueError('generation lease mismatch')
 source=Path(reqref['path']).parent/'source-manifest.json'
 if req.get('bindings',{}).get(str(source))!=sha(source):raise ValueError('generation source provenance mismatch')
 reconnect=json.loads(source.read_text()).get('reconnectEvidence'); prior=json.loads(checked(reconnect).read_text())
 if prior.get('branch')!=branch:raise ValueError('generation predecessor branch mismatch')
 from pdn_landing_generation_stage_v2 import validate
 from pdn_landing_generation_contract_v1 import validate_checkpoint
 import paired_reconnect_provenance_v7 as reconnect
 validate(req)
 authenticated=reconnect.verify(**prior)
 if authenticated['branch']!=branch or authenticated['candidate']['path']!=req.get('inputOdb') or req.get('bindings',{}).get(authenticated['candidate']['path'])!=authenticated['candidate']['sha256']:raise ValueError('generation reconnect identity mismatch')
 validate_checkpoint(req,reqref['sha256'])
 return reqref

def advance(spec_ref,work):
 spec=json.loads(checked(spec_ref).read_text());stage=spec.get('stage');branch=spec.get('branch')
 if spec.get('schema')!='acg.physical-continuation-advance.v1' or stage not in STAGES or branch not in ('reference','treatment') or spec.get('eligibleForFlow') is not False:raise ValueError('invalid advance specification')
 base=json.loads(checked(spec['baseConfig']).read_text());evidence=json.loads(checked(spec['predecessorEvidence']).read_text())
 if not isinstance(base,dict) or not isinstance(evidence,dict) or base.get('branch',branch)!=branch:raise ValueError('invalid branch or predecessor')
 module,key=STAGES[stage]
 if key is not None and key in base:raise ValueError('base config contains predecessor override')
 c=copy.deepcopy(base)
 if key is not None:c[key]=evidence
 if stage=='merge':
  request=json.loads(checked(evidence['request']).read_text())
  if request.get('branch')!=branch:raise ValueError('export predecessor branch mismatch')
 if stage in ('route-global','route-detail'):
  expected=stage.removeprefix('route-')
  if c.get('stage')!=expected or c.get('branch')!=branch:raise ValueError('route stage mismatch')
 root=Path(work)
 if not root.is_absolute() or root.exists():raise ValueError('fresh absolute work required')
 root.mkdir(parents=True);config=root/'config.json';config.write_text(json.dumps(c,sort_keys=True,indent=2)+'\n')
 builder=importlib.import_module(module)
 if stage=='reconnect':
  if set(evidence)!={'plan','receipt'}:raise ValueError('expected replay evidence')
  prepared=builder.prepare(evidence['plan'],evidence['receipt'],branch,str(checked(c['openroad'])),str(root/'prepared'))
 elif stage=='pdn-generation':
  if evidence.get('branch')!=branch:raise ValueError('reconnect predecessor branch mismatch')
  prepared=builder.prepare(spec['predecessorEvidence'],c['sourceManifest'],c['technology'],c['openroad'],str(root/'prepared'))
 elif stage=='pdn-readback':
  reqref=generation_evidence(evidence,branch)
  prepared=builder.prepare(str(checked(reqref)),str(root/'native'),str(root/'readback-manifest.json'))
  prepared={'manifest':reference(root/'readback-manifest.json'),'manifestSha256':prepared}
 else:prepared=builder.prepare(reference(config),str(root/'prepared'))
 if stage in ('reconnect','pdn-generation'):
  prep=json.loads(checked(prepared).read_text());request_ref=prep['reconnectRequest' if stage=='reconnect' else 'generationRequest']
 elif stage=='pdn-readback':request_ref=prepared['manifest']
 else:request_ref=prepared['request']
 checked(request_ref)
 result={'request':request_ref,'schema':'acg.physical-continuation-advanced.v1','stage':stage,'branch':branch,'spec':spec_ref,'predecessorEvidence':spec['predecessorEvidence'],'config':reference(config),'prepared':prepared,'nativeExecuted':False,'schedulerLeaseRequired':True,'eligibleForFlow':False,'eligibleForPpa':False}
 output=root/'advance.json';output.write_text(json.dumps(result,sort_keys=True,indent=2)+'\n');return reference(output)

def capture(advance_ref,lease_ref,run_dir,output):
 """Capture completed execution as the next stage's authenticated evidence."""
 a=json.loads(checked(advance_ref).read_text());checked(lease_ref)
 if a.get('schema')!='acg.physical-continuation-advanced.v1' or a.get('nativeExecuted') is not False:raise ValueError('invalid prepared stage')
 qref=a['request'];q=json.loads(checked(qref).read_text());run=Path(run_dir)
 if not run.is_absolute() or not run.is_dir():raise ValueError('missing execution directory')
 exe=reference(run/'result.json');inv=reference(run/'invocation.json');stage=a['stage'];branch=a['branch']
 if stage=='reconnect':
  import paired_reconnect_provenance_v7 as p
  evidence={'cts':q['ctsHandoff'],'branch':branch,'request_ref':qref,'result_ref':reference(Path(q['outputDir'])/'result.json'),'invocation_ref':inv,'execution_ref':exe,'lease_ref':lease_ref}
  p.verify(**evidence)
 elif stage=='pdn-generation':
  evidence={'generationRequest':qref,'generationExecution':exe,'generationInvocation':inv,'generationLease':lease_ref}
  generation_evidence(evidence,branch)
 elif stage=='pdn-readback':
  import paired_reconnect_provenance_v8 as p
  gen=json.loads(checked(a['predecessorEvidence']).read_text());genref=generation_evidence(gen,branch)
  source=Path(genref['path']).parent/'source-manifest.json';up=json.loads(checked(json.loads(source.read_text())['reconnectEvidence']).read_text())
  lease=json.loads(checked(lease_ref).read_text());invdata=json.loads(checked(inv).read_text())
  if (lease.get('schemaVersion')!='acg.scheduler.allocation.v1' or lease.get('operation')!='tap-replay-pdn-readback' or lease.get('plan')!=qref or lease.get('executionOutput')!=str(run) or lease.get('nativeOutput')!=q['output'] or lease.get('threads')!=1 or type(lease.get('cpu')) is not int or lease.get('nativeWallSeconds')!=1200 or lease.get('wallSeconds')!=1204 or lease.get('geometryMutation') is not False or lease.get('noRetry') is not True or invdata.get('leaseSha256')!=lease_ref['sha256'] or invdata.get('affinity')!=[lease['cpu']] or invdata.get('argv')!=[q['openroad'],'-exit','-threads','1','-python',q['script']]):raise ValueError('readback allocation mismatch')
  runner=str(Path(__file__).with_name('pdn_landing_split_readback_runner_v3.py').resolve())
  if q.get('runner')!=runner or q.get('bindings',{}).get(runner)!=sha(runner):raise ValueError('readback runner mismatch')
  if json.loads((run/'process.json').read_text())!=json.loads(checked(exe).read_text()).get('process'):raise ValueError('readback process mismatch')
  evidence={'cts':up['cts'],'branch':branch,'request_ref':up['request_ref'],'producer_result_ref':up['result_ref'],'invocation_ref':up['invocation_ref'],'execution_ref':up['execution_ref'],'lease_ref':up['lease_ref'],'pdn_request_ref':genref,'readback_manifest_ref':qref,'readback_result_ref':reference(Path(q['output'])/'result.json'),'readback_execution_ref':exe,'readback_invocation_ref':inv,'generation_execution_ref':gen['generationExecution'],'generation_invocation_ref':gen['generationInvocation'],'generation_lease_ref':gen['generationLease'],'readback_lease_ref':lease_ref}
  p.validate_authenticated_split(**evidence)
 elif stage=='merge':
  import postfill_merge_provenance_v7 as p
  iv=json.loads(checked(inv).read_text())
  if iv.get('lease')!=lease_ref:raise ValueError('merge lease mismatch')
  evidence={'request_ref':qref,'result_ref':reference(Path(q['outputDir'])/'result.json'),'invocation_ref':inv,'process_ref':reference(run/'process.json')}
  p.verify(**evidence)
 elif stage in ('route-global','route-detail'):
  import physical_route_runner_v5 as p
  evidence={'request_ref':qref,'execution_ref':exe,'invocation_ref':inv,'result_ref':reference(Path(q['nativeOutput'])/'result.json')}
  got=p.verify(**evidence)
  if got['branch']!=branch or got['stage']!=stage.removeprefix('route-'):raise ValueError('route capture mismatch')
  if json.loads(checked(inv).read_text()).get('lease')!=lease_ref:raise ValueError('route lease mismatch')
 elif stage=='fill':
  import physical_fill_provenance_v5 as p
  evidence={'request':qref,'execution':exe,'invocation':inv,'result':reference(Path(q['output'])/'result.json'),'lease':lease_ref};p.verify(**evidence)
 elif stage=='final-audit':
  from postfill_final_runner_v8 import validate_allocation
  import physical_fill_provenance_v5 as fill
  import postfill_merge_provenance_v7 as merge
  from paired_physical_flow_v1 import _require_pg_graph
  allocation=json.loads(checked(lease_ref).read_text());iv=json.loads(checked(inv).read_text());execution=json.loads(checked(exe).read_text())
  validate_allocation(allocation,qref['path'],qref['sha256'],str(run),q,iv.get('affinity',[]))
  if iv.get('requestSha256')!=qref['sha256'] or iv.get('leaseSha256')!=lease_ref['sha256'] or iv.get('argv')!=[q['openroad'],'-exit','-threads','1','-python',str(Path(__file__).with_name('postfill_final_native_v8.py').resolve())]:raise ValueError('final invocation mismatch')
  process=execution.get('process',{})
  if (execution.get('schema')!='acg.postfill-final-native-execution.v2' or execution.get('status')!='PASS' or execution.get('eligibleForFlow') is not False or execution.get('revalidationErrors')!=[] or process.get('status')!='COMPLETED' or process.get('exitCode')!=0 or process.get('groupAbsent') is not True or json.loads((run/'process.json').read_text())!=process):raise ValueError('final execution failed')
  for path,h in q['bindings'].items():
   if sha(path)!=h:raise ValueError('final input changed')
  f=fill.verify(**q['fillEvidence']);m=merge.verify(q['mergeRequest'],q['mergeResult'],q['mergeInvocation'],q['mergeProcess'])
  resultref=reference(Path(q['output'])/'result.json');result=json.loads(checked(resultref).read_text());proof=result.get('proof',{})
  if (q.get('branch')!=branch or f['candidate']!=q['finalOdb'] or m['inputOdb']!=q['finalOdb'] or result.get('schema')!='acg.postfill-final-native-result.v2' or result.get('status')!='PASS' or result.get('requestSha256')!=qref['sha256'] or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False or proof.get('finalOdb')!=q['finalOdb'] or proof.get('actualGds')!=m['candidate'] or proof.get('qualification')!='geometry_only'):raise ValueError('final proof mismatch')
  _require_pg_graph(proof.get('pgGraph'))
  evidence={'request':qref,'execution':exe,'invocation':inv,'result':resultref,'lease':lease_ref}
 elif stage=='export':
  import postfill_export_provenance_v7 as p
  evidence={'request':qref,'producer':reference(Path(q['outputDir'])/'result.json'),'invocation':inv,'execution':exe,'lease':lease_ref};p.verify(**evidence)
 else:raise ValueError('capture stage requires its dedicated authenticated handoff')
 output=Path(output)
 if not output.is_absolute() or output.exists():raise ValueError('fresh absolute evidence output required')
 output.write_text(json.dumps(evidence,sort_keys=True,indent=2)+'\n');return reference(output)

def main():
 p=argparse.ArgumentParser();p.add_argument('--spec');p.add_argument('--work');p.add_argument('--capture-advance');p.add_argument('--lease');p.add_argument('--run-dir');p.add_argument('--evidence-output');a=p.parse_args()
 if a.capture_advance:
  if a.spec or a.work or not all((a.lease,a.run_dir,a.evidence_output)):p.error('capture requires advance, lease, run-dir and evidence-output only')
  result=capture(reference(a.capture_advance),reference(a.lease),a.run_dir,a.evidence_output)
 else:
  if not a.spec or not a.work or any((a.lease,a.run_dir,a.evidence_output)):p.error('advance requires spec and work only')
  result=advance(reference(a.spec),a.work)
 print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
