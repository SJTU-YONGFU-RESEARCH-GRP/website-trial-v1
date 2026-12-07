import copy,json
from pathlib import Path
import pytest
import repair_model_parse_receipt_v1 as v


def fixture(tmp,monkeypatch):
    def put(name,value):
        p=tmp/name;p.write_text(json.dumps(value));return v.base.ref(p)
    log=tmp/'native.log';log.write_text('ACTUAL PARSER')
    binding={'path':'/binding','sha256':'a'*64}
    plan=dict(binding=binding,library={'path':'/library'},openroad={'path':'/openroad'},
        tcl={'path':'/script'},nativeSeconds=30,cleanupSeconds=3,wallSeconds=120,output=str(tmp/'actual'))
    pr=put('plan.json',plan);lr=put('lease.json',{'cpu':10})
    r=dict(status='RETAINED_MERGED_MODEL_PARSE_VERIFIED',inputsUnchanged=True,
        eligibleForFlow=False,eligibleForPpa=False,plan=pr,lease=lr,nativeLog=v.base.ref(log),
        observation={'actual':'observed'},unitScalesSi=[1],elapsedSeconds=37,retainedFiles=[],
        process=dict(pid=123,pgid=123,argv=['/openroad','-no_init','-exit','/script'],
            exitCode=0,groupAbsent=True,liveMembers=[],elapsedSeconds=.2))
    monkeypatch.setattr(v.runner,'recheck',lambda p:None)
    monkeypatch.setattr(v.runner,'verify_lease',lambda *a:None)
    monkeypatch.setattr(v.parser,'verify',lambda *a:{'actual':'observed'})
    monkeypatch.setattr(v.units,'record',lambda text,*a:[1])
    return r,binding,lambda x:put('receipt.json',x)


def test_actual_receipt_observations_recomputed(tmp_path,monkeypatch):
    r,b,put=fixture(tmp_path,monkeypatch)
    assert v.verify(put(r),b)['status']=='AUTHENTICATED_INSTALLED_MERGED_MODEL_PARSE'


@pytest.mark.parametrize('kind',['forged','argv','group','exit','log','observation','units','binding','lease','elapsed'])
def test_parser_receipt_negatives(tmp_path,monkeypatch,kind):
    r,b,put=fixture(tmp_path,monkeypatch)
    if kind=='forged':r['inputsUnchanged']=False
    if kind=='argv':r['process']['argv']=['/wrong']
    if kind=='group':r['process']['groupAbsent']=False
    if kind=='exit':r['process']['exitCode']=1
    if kind=='log':Path(r['nativeLog']['path']).write_text('CHANGED')
    if kind=='observation':r['observation']={'fake':'pass'}
    if kind=='units':r['unitScalesSi']=[1000]
    if kind=='binding':b={'path':'/other','sha256':'b'*64}
    if kind=='lease':
        def fail(*a):raise ValueError('wrong lease')
        monkeypatch.setattr(v.runner,'verify_lease',fail)
    if kind=='elapsed':r['elapsedSeconds']=121
    with pytest.raises(ValueError):v.verify(put(r),b)

