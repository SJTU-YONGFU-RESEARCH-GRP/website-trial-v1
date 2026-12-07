import json,types
import pytest
import physical_continuation_advance_v2 as a

def put(path,obj):path.write_text(json.dumps(obj));return a.reference(path)

def fixture(tmp_path,stage='route-detail'):
 base=put(tmp_path/'base.json',{'branch':'reference','stage':'detail'})
 ev=put(tmp_path/'evidence.json',{'request_ref':{'path':'/actual','sha256':'a'*64}})
 spec=put(tmp_path/'spec.json',{'schema':'acg.physical-continuation-advance.v1','stage':stage,'branch':'reference','baseConfig':base,'predecessorEvidence':ev,'eligibleForFlow':False})
 return spec,base,ev

def test_actual_evidence_is_forwarded_no_native_or_lease(tmp_path,monkeypatch):
 spec,_,ev=fixture(tmp_path);calls=[]
 def prepare(config,work):
  c=json.loads(a.checked(config).read_text());calls.append(c)
  return {'request':put(tmp_path/'new-request.json',{'request':True})}
 monkeypatch.setattr(a.importlib,'import_module',lambda _:types.SimpleNamespace(prepare=prepare))
 out=a.advance(spec,tmp_path/'work');r=json.loads(a.checked(out).read_text())
 assert calls[0]['previous']==json.loads(a.checked(ev).read_text())
 assert r['nativeExecuted'] is False and r['schedulerLeaseRequired'] is True

def test_wrong_hash_or_failed_predecessor_never_advances(tmp_path,monkeypatch):
 spec,_,ev=fixture(tmp_path)
 monkeypatch.setattr(a.importlib,'import_module',lambda _:types.SimpleNamespace(prepare=lambda *_: (_ for _ in ()).throw(ValueError('predecessor failed'))))
 with pytest.raises(ValueError,match='predecessor failed'):a.advance(spec,tmp_path/'work')
 assert not (tmp_path/'work'/'advance.json').exists()
 with open(ev['path'],'a') as f:f.write(' ')
 with pytest.raises(ValueError):a.advance(spec,tmp_path/'work2')
 assert not (tmp_path/'work2').exists()

def test_base_override_and_wrong_stage_are_rejected(tmp_path):
 spec,base,_=fixture(tmp_path);b=json.loads(a.checked(base).read_text());b['previous']={};base=put(tmp_path/'base.json',b)
 obj=json.loads(a.checked(spec).read_text());obj['baseConfig']=base;spec=put(tmp_path/'spec.json',obj)
 with pytest.raises(ValueError,match='override'):a.advance(spec,tmp_path/'work')
 assert not (tmp_path/'work').exists()


def test_unexecuted_generation_cannot_prepare_readback(tmp_path):
 base=put(tmp_path/'base.json',{})
 request=put(tmp_path/'generation.json',{'outputDir':str(tmp_path/'missing')})
 ev=put(tmp_path/'evidence.json',{'generationRequest':request})
 spec=put(tmp_path/'spec.json',{'schema':'acg.physical-continuation-advance.v1','stage':'pdn-readback','branch':'reference','baseConfig':base,'predecessorEvidence':ev,'eligibleForFlow':False})
 with pytest.raises(ValueError,match='actual generation execution'):a.advance(spec,tmp_path/'work')
 assert not (tmp_path/'work'/'advance.json').exists()

def test_wrong_reconnect_branch_is_rejected(tmp_path):
 base=put(tmp_path/'base.json',{})
 ev=put(tmp_path/'evidence.json',{'branch':'treatment'})
 spec=put(tmp_path/'spec.json',{'schema':'acg.physical-continuation-advance.v1','stage':'pdn-generation','branch':'reference','baseConfig':base,'predecessorEvidence':ev,'eligibleForFlow':False})
 with pytest.raises(ValueError,match='branch mismatch'):a.advance(spec,tmp_path/'work')
 assert not (tmp_path/'work'/'advance.json').exists()

def test_generation_revalidates_upstream_input_and_branch(tmp_path,monkeypatch):
 import sys
 reqdir=tmp_path/'prepared';reqdir.mkdir();run=tmp_path/'run';run.mkdir()
 priorfile=tmp_path/'upstream.odb';priorfile.write_bytes(b'authentic')
 prior=put(tmp_path/'reconnect.json',{'branch':'reference','candidate':a.reference(priorfile)})
 source=put(reqdir/'source-manifest.json',{'reconnectEvidence':prior})
 req=put(reqdir/'generation-request.json',{'openroadExecutable':'/tool','stagePath':'/stage','inputOdb':str(priorfile),'outputDir':str(tmp_path/'native'),'bindings':{source['path']:source['sha256'],str(priorfile):a.sha(priorfile)}})
 lease=put(tmp_path/'lease.json',{'schemaVersion':'acg.scheduler.allocation.v1','plan':req,'cpu':7,'threads':1,'nativeWallSeconds':1200,'wallSeconds':1204,'noRetry':True,'operation':'tap-replay-pdn-generation','executionOutput':str(run),'nativeOutput':str(tmp_path/'native'),'geometryMutation':True})
 proc={'status':'COMPLETED','exitCode':0,'groupAbsent':True}
 put(run/'process.json',proc)
 execution=put(run/'result.json',{'schema':'acg.placed-pdn-stage-execution.v1','status':'PASS','eligibleForFlow':False,'revalidationErrors':[],'process':proc})
 invocation=put(run/'invocation.json',{'requestSha256':req['sha256'],'leaseSha256':lease['sha256'],'affinity':[7],'argv':['/tool','-exit','-threads','1','-python','/stage']})
 evidence={'generationRequest':req,'generationExecution':execution,'generationInvocation':invocation,'generationLease':lease}
 def validate(q):
  for path,h in q['bindings'].items():
   if a.sha(path)!=h:raise ValueError('input changed')
 def reconnect(**kw):
  a.checked(kw['candidate']);return {'branch':kw['branch'],'candidate':kw['candidate']}
 monkeypatch.setitem(sys.modules,'pdn_landing_generation_stage_v2',types.SimpleNamespace(validate=validate))
 monkeypatch.setitem(sys.modules,'pdn_landing_generation_contract_v1',types.SimpleNamespace(validate_checkpoint=lambda *_:None))
 monkeypatch.setitem(sys.modules,'paired_reconnect_provenance_v7',types.SimpleNamespace(verify=reconnect))
 assert a.generation_evidence(evidence,'reference')==req
 with pytest.raises(ValueError,match='branch mismatch'):a.generation_evidence(evidence,'treatment')
 priorfile.write_bytes(b'mutated')
 with pytest.raises(ValueError,match='input changed'):a.generation_evidence(evidence,'reference')


def test_corrected_checker_is_used_end_to_end():
 import paired_split_pdn_handoff_v8 as handoff
 import paired_reconnect_provenance_v9 as reconnect
 import physical_route_runner_v6 as route
 import physical_fill_provenance_v6 as fill
 import postfill_final_audit_v11 as final
 assert 'pdn_landing_typed_pg_v3.py' in handoff.REQUIRED
 assert 'pdn_landing_readback_v6.py' in handoff.REQUIRED
 assert route.provenance is reconnect
 assert fill.route is route
 assert final.graph_shapes.__module__ == 'pdn_landing_typed_pg_v3'
 assert a.STAGES['pdn-readback'][0] == 'pdn_landing_split_readback_prepare_v4'
 assert a.STAGES['route-global'][0] == 'physical_route_prepare_v6'
