import json
import pytest
import physical_fill_prepare_v1 as p

def test_filler_preparation_enforces_detail_lineage_and_selected_lef(tmp_path,monkeypatch):
 def f(n,content='test'):
  q=tmp_path/n;q.write_text(content);return p.ref(q)
 candidate=f('detail');exe=f('openroad');lef=f('selected.lef')
 manifest=f('manifest',json.dumps({'branch':'reference','closureAudit':{'customLefFiles':[lef]}}))
 report=f('report',json.dumps({'roles':{'filler':[{'cell':'FILL'}]}}))
 monkeypatch.setattr(p.route,'verify',lambda **kw:{'stage':'detail','branch':'reference','candidate':candidate})
 monkeypatch.setattr(p.lineage,'derive',lambda *args:{'allowedMasters':['INV']})
 monkeypatch.setattr(p.support,'recheck',lambda x:None);monkeypatch.setattr(p.support,'selected_support_audit',lambda *x:None)
 monkeypatch.setattr(p.closure,'closure',lambda x:{})
 monkeypatch.setattr(p.runner,'check',lambda x:None)
 c={'schema':'acg.physical-fill-preparation-input.v1','branch':'reference','detailEvidence':{},'replay':{'plan':{},'receipt':{}},'manifest':manifest,'supportReport':report,'fillerLefs':{'FILL':lef},'openroad':exe,'timeoutSeconds':1200}
 path=tmp_path/'config';path.write_text(json.dumps(c));result=p.prepare(p.ref(path),str(tmp_path/'work'))
 assert json.loads(open(result['request']['path']).read())['inputOdb']==candidate
 c['fillerLefs']={'FILL':f('unselected.lef')};path.write_text(json.dumps(c))
 with pytest.raises(ValueError,match='selected closure'):p.prepare(p.ref(path),str(tmp_path/'other'))
