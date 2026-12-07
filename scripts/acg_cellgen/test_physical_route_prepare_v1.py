import json
import pytest
import physical_route_prepare_v1 as p

def test_route_from_authenticated_checkpoint_only(tmp_path,monkeypatch):
 def f(n):
  v=tmp_path/n;v.write_text('test');return p.ref(v)
 ck=f('ck');source=f('source');lib=f('lib');restore=f('restore');exe=f('openroad')
 platform=tmp_path/'platform';platform.mkdir();(platform/'tech').write_text('tech')
 work=tmp_path/'work';env={'PLATFORM_DIR':str(platform),'RESULTS_DIR':str(work/'native/results'),'REPORTS_DIR':str(work/'native/reports')}
 monkeypatch.setattr(p.pg,'validate_authenticated_split',lambda **kw:{'split':{'candidate':ck}})
 monkeypatch.setattr(p.policy,'validate',lambda x:env)
 monkeypatch.setattr(p.closure,'closure',lambda x:{})
 monkeypatch.setattr(p.route,'check',lambda q:None)
 def compile_action(*args,**kwargs):
  out=args[4];out.write_text('action');return {'action':p.ref(out)}
 monkeypatch.setattr(p.compiler,'prepare',compile_action)
 c={'schema':'acg.physical-route-preparation-input.v1','stage':'global','branch':'reference','splitEvidence':{},'routeSource':source,'liberty':lib,'restore':{'script':restore},'additionalLefs':[],'openroad':exe,'environmentLock':{'sourceFiles':[]},'selectedBuffer':'BUF','timeoutSeconds':1200}
 path=tmp_path/'config';path.write_text(json.dumps(c));a=p.prepare(p.ref(path),str(work));q=json.loads(open(a['request']['path']).read())
 assert q['checkpoint']==ck and q['eligibleForFlow'] is False
 with pytest.raises(ValueError,match='fresh'):p.prepare(p.ref(path),str(work))
 c['stage']='detail';c['previous']={};path.write_text(json.dumps(c));monkeypatch.setattr(p.route,'verify',lambda **kw:{'stage':'global','branch':'treatment','candidate':ck})
 with pytest.raises(ValueError,match='predecessor'):p.prepare(p.ref(path),str(tmp_path/'other'))
