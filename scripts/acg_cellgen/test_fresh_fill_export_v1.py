"""Synthetic host contracts and harmless real processes; no EDA validation."""
import copy,json,os,signal,sys,time
from pathlib import Path
from types import SimpleNamespace as N
import pytest
import fresh_fill_export_v1 as f

def artifact(p,x):
 p.write_text(json.dumps(x) if not isinstance(x,str) else x);return f.ref(p)
def lef(name='F',pin='VDD',use='POWER',cls='CORE SPACER'):
 return f'''MACRO {name}
 CLASS {cls} ;
 ORIGIN 0 0 ;
 SIZE 1 BY 2 ;
 PIN {pin}
 USE {use} ;
 END {pin}
 PIN VSS
 USE GROUND ;
 END VSS
END {name}
'''
def test_exact_filler_role_not_name_inference(tmp_path):
 r=artifact(tmp_path/'selected.lef',lef());m={'fillerRoles':{r['sha256']:['F']},'masters':{'F':{}}}
 assert f.filler_roles(r,m)==['F']
 for bad in ([],['F','F'],['UNKNOWN']):
  with pytest.raises(ValueError):f.filler_roles(r,dict(m,fillerRoles={r['sha256']:bad}))
 with pytest.raises(ValueError):f.filler_roles(r,dict(m,fillerRoles={}))
@pytest.mark.parametrize('body',[lef(cls='CORE'),lef(use='SIGNAL'),lef(use='UNKNOWN')])
def test_filler_rejects_wrong_class_or_untyped_pg(tmp_path,body):
 r=artifact(tmp_path/'selected.lef',body)
 with pytest.raises(ValueError):f.filler_roles(r,{'fillerRoles':{r['sha256']:['F']},'masters':{'F':{}}})
def test_multiple_typed_body_terminals_are_not_dropped(tmp_path):
 body=lef().replace('END F',' PIN VPB\n USE POWER ;\n END VPB\n PIN VNB\n USE GROUND ;\n END VNB\nEND F')
 r=artifact(tmp_path/'selected.lef',body);assert f.filler_roles(r,{'fillerRoles':{r['sha256']:['F']},'masters':{'F':{}}})==['F']
def test_signal_def_preserves_net_ownership():
 a='NETS 1 ;\n- n ( i A ) + ROUTED met1 ( 0 0 ) ( 10 0 ) ;\nEND NETS\n'
 assert f.signal_def(a)==f.signal_def(a.replace(' 0','   0'))
 assert f.signal_def(a)!=f.signal_def(a.replace('- n','- other'))
 with pytest.raises(ValueError):f.signal_def('')
def manifest(tmp_path):
 g=artifact(tmp_path/'common.gds','g');src=artifact(tmp_path/'source.gds','source');l=artifact(tmp_path/'source.lef',lef());ev=artifact(tmp_path/'frame.json',{})
 assembly=artifact(tmp_path/'assembly.json',{'schemaVersion':'acg.common-gds-assembly.evidence.v1','bundle':g,'sourceInventory':[{'gds':src,'masters':['F']}]})
 m={'schemaVersion':'acg.fresh-physical-export.v1','commonGds':g,'fillerRoles':{},'masters':{'F':dict(gds=src,lef=l,top='F',frameEvidence=ev)},'runtime':{},'technology':l,'layerMap':ev,'sourceProofs':[assembly]}
 mr=artifact(tmp_path/'manifest.json',m);sr=artifact(tmp_path/'support.json',{'schemaVersion':'acg.fresh-physical-support.v1','contactCatalog':ev,'export':mr})
 return {'physicalSupport':sr,'commonGds':g},m
@pytest.mark.parametrize('mutation',['common','source','master'])
def test_common_source_assembly_must_bind_every_named_master(tmp_path,mutation):
 common,m=manifest(tmp_path);assert f.export_manifest(common)[1]==m
 if mutation=='common':m['commonGds']=m['masters']['F']['gds']
 elif mutation=='source':m['masters']['F']['gds']=common['commonGds']
 else:m['masters']['F']['top']='OTHER'
 mr=artifact(tmp_path/'bad.json',m);common['physicalSupport']=artifact(tmp_path/'bad-support.json',{'schemaVersion':'acg.fresh-physical-support.v1','contactCatalog':m['layerMap'],'export':mr})
 with pytest.raises(ValueError):f.export_manifest(common)
def owner(tmp_path,wall=5,delay=0):
 q={'nativeRoot':str(tmp_path/'native'),'stageInput':{}};r=artifact(tmp_path/'request.json',q)
 bounds=dict(f.BOUNDS,wallSeconds=wall,nativeSecondsPerCall=[1,1])
 def recheck(*args,**kwargs):
  if delay:time.sleep(delay)
  return q
 o=N(SCHEMA='test',STATUS='PASS',BOUNDS=bounds,recheck=recheck,native_argv=lambda *a:[sys.executable,'-c','pass'],validate_result=lambda *a:None)
 o.lease_shape=lambda r,out,cpu:dict(f.lease_shape(r,out,cpu),task='test',nativeSecondsPerCall=[1,1],outerWallSeconds=wall)
 cpu=min(os.sched_getaffinity(0));lease=artifact(tmp_path/'lease.json',o.lease_shape(r,q['nativeRoot'],cpu));return o,r,lease,q,cpu

def test_delayed_preflight_consumes_total_deadline(tmp_path,monkeypatch):
 o,r,l,q,cpu=owner(tmp_path,wall=.01,delay=.02);monkeypatch.setattr(f.os,'sched_getaffinity',lambda _:{cpu})
 with pytest.raises(TimeoutError):f.execute_pair(o,r,l,q['nativeRoot'])
 result=f.read(f.ref(Path(q['nativeRoot'])/'receipt.json'));assert result['status']=='FAILED' and result['branches']=={}

def test_pending_cancel_during_cleanup_is_not_discarded(tmp_path,monkeypatch):
 o,r,l,q,cpu=owner(tmp_path);monkeypatch.setattr(f.os,'sched_getaffinity',lambda _:{cpu})
 real=f.os.killpg;sent=[]
 def killpg(pid,sig):
  if not sent:
   sent.append(True);os.kill(os.getpid(),signal.SIGTERM)
  return real(pid,sig)
 monkeypatch.setattr(f.os,'killpg',killpg)
 with pytest.raises(KeyboardInterrupt):f.execute_pair(o,r,l,q['nativeRoot'])
 x=f.read(f.ref(Path(q['nativeRoot'])/'receipt.json'));assert x['status']=='FAILED' and list(x['branches'])==['reference'];assert x['branches']['reference']['process']['groupAbsent'] is True

def test_failure_does_not_launch_successor(tmp_path,monkeypatch):
 o,r,l,q,cpu=owner(tmp_path);monkeypatch.setattr(f.os,'sched_getaffinity',lambda _:{cpu});o.native_argv=lambda *a:[sys.executable,'-c','raise SystemExit(3)']
 with pytest.raises(RuntimeError):f.execute_pair(o,r,l,q['nativeRoot'])
 x=f.read(f.ref(Path(q['nativeRoot'])/'receipt.json'));assert list(x['branches'])==['reference'] and x['branches']['reference']['process']['groupAbsent']


def test_support_export_and_ppa_extensions_coexist(tmp_path):
 common,m=manifest(tmp_path);support=f.read(common['physicalSupport']);support['ppa']=artifact(tmp_path/'ppa.json',{'schemaVersion':'ppa-test'})
 common['physicalSupport']=artifact(tmp_path/'extended-support.json',support)
 assert f.export_manifest(common)[1]==m
 support['unexpected']={}
 common['physicalSupport']=artifact(tmp_path/'unknown-support.json',support)
 with pytest.raises(ValueError,match='support schema'):f.export_manifest(common)
 del support['unexpected'];del support['contactCatalog']
 common['physicalSupport']=artifact(tmp_path/'missing-contact.json',support)
 with pytest.raises(ValueError,match='support schema'):f.export_manifest(common)
