import json
import pytest
import postfill_final_prepare_v3 as p

def test_prepare_derives_whitelist_and_rejects_different_odb(tmp_path,monkeypatch):
 def f(name,value):
  path=tmp_path/name;path.write_text(json.dumps(value));return p.ref(path)
 selected=f('selected.json',{'branch':'reference','closureAudit':{}})
 support=f('support.json',{})
 fillq=f('fillq.json',{'branch':'reference','manifest':selected,'supportReport':support})
 candidate=f('filled.odb',{})
 evidence={'request':fillq}; mergeev={'request_ref':f('mergeq',{}),'result_ref':f('merger',{}),'invocation_ref':f('mergei',{}),'process_ref':f('mergep',{})}
 gds=f('actual.gds',{})
 monkeypatch.setattr(p.fill,'verify',lambda **_: {'candidate':candidate,'allowedMasters':['A','TAP']})
 monkeypatch.setattr(p.merge,'verify',lambda **_: {'inputOdb':candidate,'candidate':gds})
 monkeypatch.setattr(p.closure,'closure',lambda _: {})
 monkeypatch.setattr(p,'SUP',tmp_path/'supervisor');p.SUP.write_text('')
 tool=f('openroad',{})
 config=f('config',{'schema':'acg.postfill-final-preparation-input.v1','branch':'reference','fillEvidence':evidence,'mergeEvidence':mergeev,'supportReport':support,'openroad':tool,'timeoutSeconds':1200})
 result=p.prepare(config,tmp_path/'good');q=json.loads(p.checked(result['request']).read_text());manifest=json.loads(p.checked(q['manifest']).read_text())
 assert manifest['finalAllowedMasters']==['A','TAP'] and q['finalOdb']==candidate
 monkeypatch.setattr(p.merge,'verify',lambda **_: {'inputOdb':gds,'candidate':gds})
 with pytest.raises(ValueError,match='differs'):p.prepare(config,tmp_path/'bad')
