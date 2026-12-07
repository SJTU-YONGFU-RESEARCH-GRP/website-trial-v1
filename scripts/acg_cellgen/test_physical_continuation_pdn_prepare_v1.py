import json
import pytest
import physical_continuation_pdn_prepare_v1 as m

def test_uses_only_authenticated_reconnect_and_bound_technology(tmp_path,monkeypatch):
 def f(name,content='x'):
  p=tmp_path/name;p.write_text(content);return m.ref(p)
 candidate=f('candidate');tech=f('tech');tool=f('openroad');evidence=f('evidence','{}')
 source=f('source',json.dumps({'bindings':{tech['path']:tech['sha256']}}))
 monkeypatch.setattr(m.reconnect,'verify',lambda **kw:{'candidate':candidate})
 def fake(placed,technology,manifest,openroad,output,request_path,*args):
  assert placed==candidate['path'] and technology==tech['path']
  assert json.loads(open(manifest).read())['bindings'][placed]==candidate['sha256']
  open(request_path,'w').write('{}')
 monkeypatch.setattr(m.generation,'prepare',fake)
 result=m.prepare(evidence,source,tech,tool,str(tmp_path/'work'))
 assert json.loads(open(result['path']).read())['candidate']==candidate
 with pytest.raises(ValueError,match='fresh'):m.prepare(evidence,source,tech,tool,str(tmp_path/'work'))
 bad=f('bad');bad_source=f('badsource',json.dumps({'bindings':{bad['path']:bad['sha256']}}))
 with pytest.raises(ValueError,match='technology'):m.prepare(evidence,bad_source,tech,tool,str(tmp_path/'other'))
