"""Pure binding between a saved-AP frame audit and merge inputs.

This checks identity and geometry only. Caller must additionally authenticate
actual audit execution, request/result hashes and transitive export lineage.
"""
def validate(merge, audit_request, audit_result, inventory):
 if (audit_request.get('schema')!='acg.postfill-source-frame-audit-request.v2'
     or audit_request.get('exportProtocol')!='acg.saved-ap-fill.v1'
     or audit_request.get('eligibleForFlow') is not False
     or audit_result.get('schema')!='acg.postfill-source-frame-audit-result.v2'
     or audit_result.get('exportProtocol')!='acg.saved-ap-fill.v1'
     or audit_result.get('request')!=merge.get('frameAuditRequest')
     or audit_result.get('status')!='PASS' or audit_result.get('eligibleForFlow') is not False):
  raise ValueError('invalid saved-AP frame audit')
 e=audit_request['exportEvidence']
 if any(e[k]!=merge[v] for k,v in (('request','exportRequest'),('producer','exportResult'),('invocation','exportInvocation'),('execution','exportExecution'),('lease','exportLease'))):raise ValueError('frame/export mismatch')
 if audit_request['inventory']!=inventory or audit_result['inventory']!=inventory:raise ValueError('frame inventory mismatch')
 declared={**audit_request['masters'],**audit_request.get('legacyMasters',{})}
 masters=merge['masters']; observed=audit_result['masters']
 if set(declared)!=set(masters) or set(observed)!=set(masters):raise ValueError('frame master closure mismatch')
 frames={}
 for name,m in masters.items():
  d=declared[name];a=observed[name]
  if any(d[k]!=m[k] or a[k]!=m[k] for k in ('gds','lef')):raise ValueError('frame master source mismatch '+name)
  if 'sourceFrameNm' in a:
   if d.get('top')!=name or m.get('top')!=name or a.get('top')!=name or d.get('sourceFrameNm')!=a['sourceFrameNm']:raise ValueError('frame top/offset mismatch '+name)
   offset=a['sourceFrameNm']
  else:
   if d.get('sourceFrameNm')!=[0,0] or a.get('kind')!='normalized-inverse-exact-v1' or a.get('allShapesTextPropertiesExact') is not True or m.get('top')!=name or d.get('frameEvidence')!=m.get('frameEvidence') or a.get('frameEvidence')!=m.get('frameEvidence'):raise ValueError('invalid normalized frame '+name)
   offset=[0,0]
  if len(offset)!=2 or any(type(x)!=int for x in offset) or ('sourceFrameNm' in m and m['sourceFrameNm']!=offset):raise ValueError('bad frame offset '+name)
  frames[name]=list(offset)
 return frames
