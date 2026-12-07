"""Diagnostic CTS7 split-PDN lineage and final physical audit adapter.

No flow authorization. Reconnect inventories and actual-GDS closure must be
created by separately bound native checkers; this module does not create them.
"""
import hashlib,json
from pathlib import Path

CTS7_SHA='571b15bc0428d0a3c185f5f793912b5e85aa410774e0f49663df9aa572d60b84'
HERE=Path(__file__).resolve().parent
REQUIRED=('pdn_landing_readback_v5.py','pdn_landing_pg_graph_v2.py','pdn_landing_typed_pg_v2.py','pdn_landing_stage_policy_v4.py','pdn_landing_generation_stage_v1.py','pdn_landing_split_readback_v1.py')

def sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()

def checked(ref):
 if not isinstance(ref,dict) or set(ref)!={'path','sha256'}:raise ValueError('invalid file reference')
 p=Path(ref['path'])
 if not p.is_absolute() or sha(p)!=ref['sha256']:raise ValueError('file binding mismatch')
 return p

def _load(ref):return json.loads(checked(ref).read_text())

def validate_reconnect(before,after):
 """Compare complete inventories after serialization; no implicit PG additions."""
 for inv in (before,after):
  if inv.get('schema')!='acg.pg-reconnect-inventory.v1':raise ValueError('invalid reconnect inventory')
  if not isinstance(inv.get('geometryDigest'),str) or not isinstance(inv.get('signalNetlistDigest'),str):raise ValueError('missing invariant digest')
  if not isinstance(inv.get('terminals'),list) or not inv['terminals']:raise ValueError('missing terminal inventory')
 if (before['geometryDigest'],before['signalNetlistDigest'])!=(after['geometryDigest'],after['signalNetlistDigest']):raise ValueError('reconnect changed geometry or signal netlist')
 def index(inv):
  result={}
  for t in inv['terminals']:
   if set(t)!={'instance','pin','type','net','netType','special'} or t['type'] not in ('POWER','GROUND','OTHER'):raise ValueError('invalid terminal')
   k=(t['instance'],t['pin'])
   if not all(isinstance(x,str) and x for x in k) or k in result:raise ValueError('duplicate terminal')
   result[k]=t
  return result
 a,b=index(before),index(after)
 if a.keys()!=b.keys():raise ValueError('terminal membership changed')
 pg={'POWER':0,'GROUND':0}
 for k,t in a.items():
  u=b[k]
  if t['type']!=u['type']:raise ValueError('terminal type changed')
  if t['type']=='OTHER':
   if t!=u:raise ValueError('non-PG terminal changed')
  else:
   name={'POWER':'VDD','GROUND':'VSS'}[t['type']]
   if t['net'] not in (None,name) or u['net']!=name or u['netType']!=t['type'] or u['special'] is not True:raise ValueError('incorrect PG binding')
   pg[t['type']]+=1
 if not all(pg.values()):raise ValueError('both PG classes required')
 return {'terminalCount':len(a),'powerTerminals':pg['POWER'],'groundTerminals':pg['GROUND']}

def validate_lineage(cts_ref,branch,reconnect_input):
 if cts_ref.get('sha256')!=CTS7_SHA:raise ValueError('not authenticated CTS7 handoff')
 cts=_load(cts_ref)
 if cts.get('schemaVersion')!='acg.postcts-physical-preparation-handoff.v1' or branch not in ('reference','treatment'):raise ValueError('invalid CTS7 lineage')
 origin=cts['branches'][branch]['checkpoint'];checked(origin)
 # Tap-modified or re-CTS derivatives require a future explicit lineage version;
 # they cannot be asserted using this CTS7-only adapter.
 if reconnect_input!=origin:raise ValueError('reconnect input is not exact CTS7 checkpoint')
 return origin

def validate_split(cts_ref,branch,reconnect_input,reconnected,before_ref,after_ref,request_ref,manifest_ref,result_ref,execution_ref,invocation_ref,generation_execution_ref,generation_invocation_ref):
 validate_lineage(cts_ref,branch,reconnect_input);checked(reconnected)
 before=_load(before_ref);after=_load(after_ref)
 if before.get('odb')!=reconnect_input or after.get('odb')!=reconnected:raise ValueError('inventory ODB mismatch')
 counts=validate_reconnect(before,after)
 req=_load(request_ref);m=_load(manifest_ref);result=_load(result_ref);run=_load(execution_ref);invocation=_load(invocation_ref)
 if req.get('inputOdb')!=reconnected['path'] or req.get('bindings',{}).get(reconnected['path'])!=reconnected['sha256']:raise ValueError('request not bound to reconnect ODB')
 for name in REQUIRED:
  p=str(HERE/name)
  if m.get('bindings',{}).get(p)!=sha(p) or (name!='pdn_landing_split_readback_v1.py' and req.get('bindings',{}).get(p)!=sha(p)):raise ValueError('required helper not bound: '+name)
 from pdn_landing_split_readback_v1 import check
 if m.get('originalRequest')!=request_ref['path'] or m.get('bindings',{}).get(request_ref['path'])!=request_ref['sha256']:raise ValueError('request mismatch')
 check(m)
 if result_ref['path']!=str(Path(m['output'])/'result.json'):raise ValueError('readback result path mismatch')
 gen=_load(generation_execution_ref);gen_inv=_load(generation_invocation_ref);gp=gen.get('process',{})
 if gen.get('schema')!='acg.placed-pdn-stage-execution.v1' or gen.get('status')!='PASS' or gen.get('eligibleForFlow') is not False or gen.get('revalidationErrors')!=[] or gp.get('status')!='COMPLETED' or gp.get('exitCode')!=0 or gp.get('groupAbsent') is not True or gen_inv.get('requestSha256')!=request_ref['sha256']:raise ValueError('generation execution failed')
 if invocation.get('manifestSha256')!=manifest_ref['sha256']:raise ValueError('invocation mismatch')
 process=run.get('process',{})
 if run.get('status')!='PASS' or run.get('eligibleForFlow') is not False or run.get('revalidationErrors')!=[] or process.get('status')!='COMPLETED' or process.get('exitCode')!=0 or process.get('groupAbsent') is not True:raise ValueError('readback execution failed')
 if result.get('schema')!='acg.pdn-readback-resume-result.v1' or result.get('status')!='PASS' or result.get('eligibleForFlow') is not False or result.get('manifestSha256')!=manifest_ref['sha256'] or result.get('originalRequest')!=request_ref['path']:raise ValueError('readback result mismatch')
 proof=result.get('proof',{})
 if proof.get('schema')!='acg.pdn-landing-readback.v1' or proof.get('qualification')!='geometry_only' or proof.get('union',{}).get('exact') is not True or proof['union'].get('mismatches')!=[]:raise ValueError('union not proven')
 from paired_physical_flow_v1 import _require_pg_graph
 _require_pg_graph(proof.get('pgGraph'))
 return {'schema':'acg.cts7-split-pdn-verified.v1','branch':branch,'cts':cts_ref,'reconnected':reconnected,'request':request_ref,'manifest':manifest_ref,'candidate':{'path':m['candidate'],'sha256':m['bindings'][m['candidate']]},'terminalCounts':counts,'eligibleForFlow':False}

def validate_actual_gds_closure(final_odb,actual_gds,closure,actual_master_counts):
 """Validate a separately produced actual-GDS closure; not a GDS verifier."""
 checked(final_odb);checked(actual_gds)
 if closure.get('schema')!='acg.actual-routed-gds-closure.v1' or closure.get('finalOdb')!=final_odb or closure.get('actualGds')!=actual_gds:raise ValueError('final closure identity mismatch')
 counts=closure.get('actualMasterCounts')
 if not isinstance(counts,dict) or not counts or counts!=actual_master_counts or any(type(n)!=int or n<=0 for n in counts.values()):raise ValueError('actual master inventory mismatch')
 if closure.get('allActualMastersPresent') is not True or closure.get('physicalUnionExact') is not True or closure.get('textIdentityExact') is not True:raise ValueError('actual GDS geometry not verified')
 # Reject a superset or library file masquerading as the actual final export.
 if closure.get('kind')!='postfill-routed-chip-export' or closure.get('eligibleForFlow') is not False:raise ValueError('not a postfill routed export')
 return sorted(counts)

def _audit_final_block_unbound(block,odb,final_odb,actual_gds,closure,manifest,support_report):
 """Native entry: caller MUST independently establish closure provenance."""
 from paired_physical_flow_v1 import final_native_inventory,_collect_final,_require_pg_graph
 from pdn_landing_pg_graph_v2 import check
 from pdn_landing_typed_pg_v2 import graph_shapes
 from pdn_landing_stage_policy_v4 import screen_stripes
 from pdn_landing_generation_stage_v1 import SPACING
 inventory=final_native_inventory(block,manifest,support_report)
 validate_actual_gds_closure(final_odb,actual_gds,closure,inventory['masterCounts'])
 actual=_collect_final(block,odb);wires=actual['wires']+actual['regularWires']
 graph=check(graph_shapes(actual,['VDD','VSS'])+actual['regularWires'],['VDD','VSS'],10000);_require_pg_graph(graph)
 pg=[s for s in wires if s.get('net') in ('VDD','VSS')];signal=[s for s in wires if s.get('net') not in ('VDD','VSS')]
 screen_stripes(pg,actual['obstacles']+signal,dict(SPACING,via4=800,met5=1600))
 checked(final_odb);checked(actual_gds)
 return {'schema':'acg.cts7-postfill-final-audit.v1','finalOdb':final_odb,'actualGds':actual_gds,'inventory':inventory,'pgGraph':graph,'qualification':'geometry_only','eligibleForFlow':False,'eligibleForPpa':False}

def audit_final_native(final_odb,actual_gds,closure,manifest,support_report,verified):
 """Reserved entry point; do not accept an unauthenticated closure report."""
 raise NotImplementedError('authenticated actual-GDS closure producer and final-route lineage are not yet bound')
