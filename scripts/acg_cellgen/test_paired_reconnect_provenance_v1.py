import json
from pathlib import Path
import pytest
import paired_reconnect_provenance_v1 as m

def test_binding_and_rejections(tmp_path,monkeypatch):
 def write(name,obj):
  p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(obj));return {'path':str(p),'sha256':m.sha(p)}
 def raw(name):
  p=tmp_path/name;p.write_text(name);return {'path':str(p),'sha256':m.sha(p)}
 original=raw('in.odb'); candidate=raw('reconnected.odb'); lease=raw('lease'); cts=raw('cts')
 before=write('before.json',{'odb':original});after=write('after.json',{'odb':candidate})
 counts={'terminalCount':2,'powerTerminals':1,'groundTerminals':1}
 monkeypatch.setattr(m,'validate_lineage',lambda *args: original)
 monkeypatch.setattr(m,'validate_reconnect',lambda *args: counts)
 script=str(Path(m.__file__).with_name('postcts_pg_reconnect_v1.py').resolve())
 q={'schema':'acg.postcts-pg-reconnect-request.v1','eligibleForFlow':False,'ctsHandoff':cts,'branch':'reference','inputOdb':original['path'],'outputDir':str(tmp_path),'openroad':'/tool/openroad','bindings':{original['path']:original['sha256'],script:m.sha(script),str(Path(m.__file__).with_name('postcts_pg_reconnect_runner_v1.py').resolve()):m.sha(Path(m.__file__).with_name('postcts_pg_reconnect_runner_v1.py'))}}
 req=write('request.json',q)
 def result(**overrides):
  d={'schema':'acg.postcts-pg-reconnect-result.v1','status':'PASS','eligibleForFlow':False,'requestSha256':req['sha256'],'input':original,'output':candidate,'before':before,'after':after,'counts':counts};d.update(overrides);return write('result.json',d)
 invocation=write('run/invocation.json',{'requestSha256':req['sha256'],'leaseSha256':lease['sha256'],'argv':['/tool/openroad','-exit','-threads','1','-python',script]})
 def execution(**overrides):
  d={'schema':'acg.postcts-pg-reconnect-execution.v1','status':'PASS','eligibleForFlow':False,'revalidationErrors':[],'process':{'status':'COMPLETED','exitCode':0,'groupAbsent':True}};d.update(overrides);write('run/process.json',d['process']);return write('run/result.json',d)
 assert m.verify(cts,'reference',req,result(),invocation,execution(),lease)['candidate']==candidate
 with pytest.raises(ValueError):m.verify(cts,'reference',req,result(requestSha256='0'*64),invocation,execution(),lease)
 with pytest.raises(ValueError):m.verify(cts,'reference',req,result(),invocation,execution(process={'status':'COMPLETED','exitCode':0,'groupAbsent':False}),lease)
 candidate_path=Path(candidate['path']);candidate_path.write_text('mutated')
 with pytest.raises(ValueError):m.verify(cts,'reference',req,result(),invocation,execution(),lease)

def test_split_cannot_bypass_authenticated_candidate(monkeypatch):
 import paired_split_pdn_handoff_v1 as original
 monkeypatch.setattr(m,'verify',lambda *args:{'candidate':{'path':'/actual','sha256':'a'}})
 monkeypatch.setattr(m,'load',lambda *args:{'input':{},'output':{},'before':{},'after':{}})
 monkeypatch.setattr(original,'validate_split',lambda *args:{'reconnected':{'path':'/other','sha256':'b'}})
 with pytest.raises(ValueError,match='differs from reconnect'):
  m.validate_authenticated_split(*([{}]*14))
