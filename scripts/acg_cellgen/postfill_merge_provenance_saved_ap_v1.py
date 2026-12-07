"""Verify a source-bound post-fill GDS merge; does not authorize a flow.

Actual routed-ODB lineage and final PG/DRC verification remain separate gates.
"""
import json,importlib.util
from pathlib import Path
from paired_split_pdn_handoff_v1 import checked,sha

def load(ref):return json.loads(checked(ref).read_text())

def verify(request_ref, result_ref, invocation_ref, process_ref):
 q=load(request_ref);r=load(result_ref);inv=load(invocation_ref);proc=load(process_ref)
 if q.get('schema')!='acg.postfill-gds-merge-saved-ap-request.v1' or q.get('eligibleForFlow') is not False or q.get('exportProtocol')!='acg.saved-ap-fill.v1':raise ValueError('bad merge request')
 exportq=load(q['exportRequest']); matches=[p for p in exportq['bindings'] if Path(p).name=='postfill_export_provenance_saved_ap_v1.py']
 if len(matches)!=1 or sha(matches[0])!=exportq['bindings'][matches[0]]:raise ValueError('missing bound export verifier')
 spec=importlib.util.spec_from_file_location('_bound_export_provenance',matches[0]);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
 bound=mod.verify(q['exportRequest'],q['exportResult'],q['exportInvocation'],q['exportExecution'],q['exportLease'])
 for ref in [q['technology'],q['layerMap'],q['frameAuditRequest']]+q['lefFiles']:
  checked(ref)
 for master in q['masters'].values():
  for ref in [master['gds'],master['lef']]+([master['frameEvidence']] if 'frameEvidence' in master else [])+list(master.get('frameProvenance',{}).values()):checked(ref)
 output=Path(q['outputDir'])
 if Path(result_ref['path'])!=output/'result.json' or r.get('schema')!='acg.postfill-gds-merge-result.v1' or r.get('status')!='PASS' or r.get('eligibleForFlow') is not False:raise ValueError('invalid merge result')
 if r.get('requestSha256')!=request_ref['sha256'] or r.get('inputOdb')!=bound['inputOdb'] or r.get('exportResult')!=q['exportResult']:raise ValueError('merge provenance mismatch')
 import postfill_merge_frame_binding_saved_ap_v1 as frame_binding
 for source in (str(Path(frame_binding.__file__).resolve()),str(Path(__file__).with_name('postfill_source_frame_audit_saved_ap_v1.py').resolve())):
  if exportq['bindings'].get(source)!=sha(source):raise ValueError('unbound frame audit source')
 audit_request=load(q['frameAuditRequest']); audit=load(r['frameAudit'])
 if Path(r['frameAudit']['path'])!=Path(audit_request['output']):raise ValueError('frame audit output mismatch')
 frame_binding.validate(q,audit_request,audit,bound['inventory'])
 candidate=r['candidate'];checked(candidate)
 if Path(candidate['path'])!=output/'candidate.gds':raise ValueError('unexpected candidate')
 if set(r.get('masterCounts',{}))!=set(q['masters']) or any(type(x)!=int or x<1 for x in r['masterCounts'].values()):raise ValueError('unexpected actual masters')
 if not all(r.get('typedPgShapeCounts',{}).get(x,0)>0 for x in ('POWER','GROUND')):raise ValueError('missing typed PG shape coverage')
 lease=load(inv['lease']);execution_path=Path(process_ref['path']).parent/'result.json'
 execution=json.loads(execution_path.read_text())
 if (lease.get('schemaVersion')!='acg.scheduler.allocation.v1' or lease.get('operation')!='postfill-gds-merge' or lease.get('plan')!=request_ref or lease.get('executionOutput')!=str(execution_path.parent) or lease.get('nativeOutput')!=q['outputDir'] or lease.get('threads')!=1 or type(lease.get('cpu')) is not int or inv.get('affinity')!=[lease['cpu']] or type(lease.get('nativeWallSeconds')) is not int or not 1<=lease['nativeWallSeconds']<=240 or lease.get('wallSeconds')!=lease['nativeWallSeconds']+4 or lease.get('noRetry') is not True):raise ValueError('merge lease mismatch')
 if (execution.get('schema')!='acg.postfill-gds-merge-execution.v1' or execution.get('status')!='PASS' or execution.get('eligibleForFlow') is not False or execution.get('eligibleForPpa') is not False or execution.get('process')!=proc):raise ValueError('merge execution mismatch')
 argv=inv.get('argv',[])
 if inv.get('request')!=request_ref or proc.get('argv')!=argv or len(argv)!=8 or argv[1:3]!=['-b','-r'] or argv[4:6]!=['-rd','request='+request_ref['path']] or argv[6:]!=['-rd','request_sha256='+request_ref['sha256']]:raise ValueError('merge invocation mismatch')
 if proc.get('status')!='COMPLETED' or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True:raise ValueError('merge process failed')
 # The runnable pack's immutable input list includes these executables and sources.
 if not Path(argv[0]).is_absolute() or not Path(argv[3]).is_absolute():raise ValueError('nonabsolute tool/source')
 bindings=load(q['exportRequest'])['bindings']
 if any(bindings.get(p)!=sha(p) for p in (argv[0],argv[3])):raise ValueError('unbound merge tool/source')
 for ref in (request_ref,result_ref,invocation_ref,process_ref):checked(ref)
 return {'inputOdb':bound['inputOdb'],'candidate':candidate,'masterCounts':r['masterCounts'],'typedPgShapeCounts':r['typedPgShapeCounts'],'eligibleForFlow':False,'limitations':['final route lineage, PG graph and independent PV are not established']}
