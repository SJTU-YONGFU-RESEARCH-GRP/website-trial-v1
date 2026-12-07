"""Bind a post-CTS reconnect result to its request and completed native run.

This is a diagnostic provenance check, not a physical or flow qualification.
The prior v1 producer and its evidence remain immutable.
"""
from pathlib import Path
import json
from paired_split_pdn_handoff_v7 import checked, sha, validate_lineage, validate_reconnect

def load(ref):
 return json.loads(checked(ref).read_text())

def verify(cts, branch, request_ref, result_ref, invocation_ref, execution_ref, lease_ref):
 q=load(request_ref); result=load(result_ref); inv=load(invocation_ref); execution=load(execution_ref)
 checked(lease_ref)
 if q.get('schema')!='acg.postcts-pg-reconnect-request.v1' or q.get('eligibleForFlow') is not False: raise ValueError('invalid request')
 origin=validate_lineage(cts,branch,{'path':q['inputOdb'],'sha256':q['bindings'][q['inputOdb']]})
 if q.get('ctsHandoff')!=cts or q.get('branch')!=branch: raise ValueError('CTS binding mismatch')
 for p,h in q['bindings'].items():
  if not Path(p).is_absolute() or sha(p)!=h: raise ValueError('binding mismatch: '+p)
 out=Path(q['outputDir'])
 if result_ref['path']!=str(out/'result.json'): raise ValueError('unexpected producer result path')
 if result.get('schema')!='acg.postcts-pg-reconnect-result.v1' or result.get('status')!='PASS' or result.get('eligibleForFlow') is not False or result.get('requestSha256')!=request_ref['sha256'] or result.get('input')!=origin: raise ValueError('producer result mismatch')
 before=result.get('before');after=result.get('after');candidate=result.get('output')
 if before.get('path')!=str(out/'before.json') or after.get('path')!=str(out/'after.json') or candidate.get('path')!=str(out/'reconnected.odb'): raise ValueError('unexpected producer artifact path')
 b=load(before);a=load(after);checked(candidate)
 if b.get('odb')!=origin or a.get('odb')!=candidate: raise ValueError('inventory identity mismatch')
 counts=validate_reconnect(b,a)
 if counts!=result.get('counts'): raise ValueError('inventory count mismatch')
 if inv.get('requestSha256')!=request_ref['sha256'] or inv.get('leaseSha256')!=lease_ref['sha256']: raise ValueError('invocation binding mismatch')
 argv=inv.get('argv');script=str(Path(__file__).with_name('postcts_pg_reconnect_v7.py').resolve())
 if argv!=[q['openroad'],'-exit','-threads','1','-python',script] or q['bindings'].get(script)!=sha(script): raise ValueError('native command mismatch')
 run_dir=Path(execution_ref['path']).parent
 if Path(invocation_ref['path'])!=run_dir/'invocation.json' or Path(execution_ref['path'])!=run_dir/'result.json': raise ValueError('execution artifacts not colocated')
 runner=str(Path(__file__).with_name('postcts_pg_reconnect_runner_v7.py').resolve())
 if q['bindings'].get(runner)!=sha(runner): raise ValueError('runner source mismatch')
 p=execution.get('process',{})
 if json.loads((run_dir/'process.json').read_text())!=p: raise ValueError('process record mismatch')
 if execution.get('schema')!='acg.postcts-pg-reconnect-execution.v1' or execution.get('status')!='PASS' or execution.get('eligibleForFlow') is not False or execution.get('revalidationErrors')!=[] or p.get('status')!='COMPLETED' or p.get('exitCode')!=0 or p.get('groupAbsent') is not True: raise ValueError('native execution not clean')
 return {'schema':'acg.authenticated-postcts-reconnect.v1','cts':cts,'branch':branch,'request':request_ref,'result':result_ref,'invocation':invocation_ref,'execution':execution_ref,'lease':lease_ref,'candidate':candidate,'counts':counts,'eligibleForFlow':False}

def validate_authenticated_split(cts,branch,request_ref,producer_result_ref,invocation_ref,execution_ref,lease_ref,pdn_request_ref,readback_manifest_ref,readback_result_ref,readback_execution_ref,readback_invocation_ref,generation_execution_ref,generation_invocation_ref,generation_lease_ref,readback_lease_ref):
 """Link the existing strict split-PDN check to a proven native reconnect."""
 from paired_split_pdn_handoff_v7 import validate_split
 from physical_continuation_advance_v1 import generation_evidence
 generation_evidence({'generationRequest':pdn_request_ref,'generationExecution':generation_execution_ref,'generationInvocation':generation_invocation_ref,'generationLease':generation_lease_ref},branch)
 m=load(readback_manifest_ref); iv=load(readback_invocation_ref); lease=load(readback_lease_ref); run=Path(readback_execution_ref['path']).parent
 if (lease.get('schemaVersion')!='acg.scheduler.allocation.v1' or lease.get('operation')!='tap-replay-pdn-readback' or lease.get('plan')!=readback_manifest_ref or lease.get('executionOutput')!=str(run) or lease.get('nativeOutput')!=m['output'] or lease.get('threads')!=1 or type(lease.get('cpu')) is not int or lease.get('nativeWallSeconds')!=1200 or lease.get('wallSeconds')!=1204 or lease.get('geometryMutation') is not False or lease.get('noRetry') is not True or iv.get('leaseSha256')!=readback_lease_ref['sha256'] or iv.get('affinity')!=[lease['cpu']] or iv.get('argv')!=[m['openroad'],'-exit','-threads','1','-python',m['script']]):raise ValueError('readback allocation mismatch')
 if json.loads((run/'process.json').read_text())!=load(readback_execution_ref).get('process'):raise ValueError('readback process mismatch')
 auth=verify(cts,branch,request_ref,producer_result_ref,invocation_ref,execution_ref,lease_ref)
 producer=load(producer_result_ref)
 result=validate_split(cts,branch,producer['input'],producer['output'],producer['before'],producer['after'],pdn_request_ref,readback_manifest_ref,readback_result_ref,readback_execution_ref,readback_invocation_ref,generation_execution_ref,generation_invocation_ref)
 if result['reconnected']!=auth['candidate']:raise ValueError('split candidate differs from reconnect')
 return {'schema':'acg.authenticated-tap-replay-split-pdn.v2','reconnect':auth,'split':result,'eligibleForFlow':False}
