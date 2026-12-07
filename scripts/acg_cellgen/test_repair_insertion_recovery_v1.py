import copy
import json
from pathlib import Path
import pytest
import repair_insertion_recovery_v1 as recovery
import common_eda_units_v1 as units


def write(tmp,name,value):
    p=tmp/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(value))
    return recovery.ref(p)


def unit_log():
    lines=[]
    for tag in ('ACG_COMMON_BEFORE_RC','ACG_COMMON_AFTER_SOURCE','ACG_COMMON_FINAL'):
        lines += [tag+'_UNITS '+' '.join(map(str,units.SCALES)),tag+'_ROUNDTRIP '+' '.join(['1']*8)]
    for tag in ('ACG_COMMON_AFTER_SOURCE','ACG_COMMON_FINAL'):
        lines.append(tag+'_RC '+' '.join(map(str,units.WIRE_RC)))
    return '\n'.join(lines)+'\nACG_RECOVERED_INSERTION_AUDIT_COMPLETE\n'


def test_native_si_observation_requires_all_restored_and_final_values():
    observation=recovery.verify_observation({},unit_log())
    assert observation['activity']=='UNAVAILABLE_NOT_VALIDATED_AT_RECOVERY'
    assert observation['units']['finalWireRcSi']==list(units.WIRE_RC)
    with pytest.raises(ValueError): recovery.verify_observation({},unit_log().replace('ACG_COMMON_FINAL_RC ','WRONG '))
    with pytest.raises(ValueError): recovery.verify_observation({},unit_log().replace(str(units.WIRE_RC[0]),'0'))


def fixtures(tmp,monkeypatch):
    ref=lambda n,v:write(tmp,n,v)
    original=ref('request.json',dict(openroad={'path':'/exact/openroad'},source={'path':'/exact/split.py'}))
    branch='reference'; work=tmp/'old'/'reference-insert'; work.mkdir(parents=True)
    old=dict(master='DRV',fixed=False,bbox=[0,0,1,1],orient='R0',status='PLACED',pg={'VDD':dict(type='POWER',net='VDD')})
    before=dict(instances={'original':old},terminals={'I:original/Y':dict(direction='OUTPUT',type='SIGNAL',net='n'),'B:out':dict(direction='OUTPUT',type='SIGNAL',net='n')})
    after=copy.deepcopy(before); after['instances']['newbuf']=dict(old,master='BUF',pg={'VDD':dict(type='POWER',net=None)})
    after['terminals']['B:out']['net']='m'
    after['terminals'].update({'I:newbuf/A':dict(direction='INPUT',type='SIGNAL',net='n'),'I:newbuf/Y':dict(direction='OUTPUT',type='SIGNAL',net='m')})
    before_ref=ref('old/reference-insert/before.json',before); after_ref=ref('old/reference-insert/after.json',after)
    checkpoint=work/'repair-design.odb'; checkpoint.write_bytes(b'actual retained bytes'); checkpoint_ref=recovery.ref(checkpoint)
    historical=tmp/'old/reference-insert.log';historical.write_text('repair_design returned')
    process=dict(argv=recovery.split.stage_argv(json.loads(Path(original['path']).read_text()),original,branch,'insert',work),groupAbsent=True,liveMembers=[],elapsedSeconds=120)
    failed_ref=ref('old/receipt.json',dict(status='FAILED',request=original,inputsUnchanged=True,error='TimeoutExpired: original',branches={branch:dict(status='FAILED',stages={'insert':dict(process=process)})},retainedFiles=[before_ref,after_ref,checkpoint_ref,recovery.ref(historical)]))
    effective=dict(openroad={'path':'/exact/openroad'},branches={branch:dict(roles={'cts_buffer':['BUF','Y']},allowedMasters=['DRV','BUF'])})
    plan=dict(branch=branch,originalRequest=original,failedReceipt=failed_ref,before=before_ref,after=after_ref,checkpoint=checkpoint_ref,historicalLog=recovery.ref(historical),source={'path':'/exact/recovery.py'})
    plan_ref=ref('plan.json',plan)
    monkeypatch.setattr(recovery,'recheck',lambda p:effective)
    out=tmp/'recovered';out.mkdir()
    lease=ref('lease.json',dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-insertion-recovery-v1',plan=plan_ref,planSha256=plan_ref['sha256'],output=str(out),threads=1,serialCalls=1,nativeSecondsPerCall=300,cleanupSecondsPerCall=3,wallSeconds=420,maxSeconds=420,noRetry=True,cpu=10))
    result=dict(schemaVersion=recovery.SCHEMA,status='FRESH_RETAINED_INSERTION_AUDIT_ONLY',plan=plan_ref,originalRequest=original,failedReceipt=failed_ref,branch=branch,originalNativeStatus='TIMEOUT',checkpoint=checkpoint_ref,before=before_ref,after=after_ref,legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False,activity='UNAVAILABLE_NOT_VALIDATED_AT_RECOVERY',power='UNAVAILABLE',topology=recovery.base.audit_topology(before,after,'BUF','Y',{'DRV','BUF'}),typedPgInventoryDigest=recovery.digest({n:v['pg'] for n,v in after['instances'].items()}))
    result_ref=ref('recovered/native/result.json',result)
    log=out/'native.log';log.write_text(unit_log())
    process=dict(argv=['/exact/openroad','-no_init','-exit','-python','/exact/recovery.py','native',plan_ref['path'],plan_ref['sha256'],str(out/'native')],exitCode=0,groupAbsent=True,liveMembers=[],pid=123,pgid=123,elapsedSeconds=20)
    receipt=dict(schemaVersion=recovery.SCHEMA,status='STRUCTURAL_INSERTION_RECOVERED',plan=plan_ref,inputsUnchanged=True,historicalFailure=failed_ref,originalRequest=original,originalNativeStatus='TIMEOUT',eligibleForFlow=False,eligibleForPpa=False,lease=lease,process=process,elapsedSeconds=40,result=result_ref,checkpoint=checkpoint_ref,nativeLog=recovery.ref(log),observation=recovery.verify_observation(plan,unit_log()),retainedFiles=[result_ref,recovery.ref(log)])
    return plan_ref,receipt,out,plan


def test_successful_fresh_audit_does_not_relabel_timeout(tmp_path,monkeypatch):
    plan_ref,receipt,out,plan=fixtures(tmp_path,monkeypatch)
    recovery.validate_failed(plan)
    receipt_ref=write(out,'receipt.json',receipt)
    result=recovery.verify(plan_ref,receipt_ref)
    assert result['originalNativeStatus']=='TIMEOUT'
    assert result['legalPlacement'] is False
    assert json.loads(Path(plan['failedReceipt']['path']).read_text())['status']=='FAILED'


@pytest.mark.parametrize('mutation',['forged_status','argv','lease','exit','cleanup','changed_log','activity','topology','pg'])
def test_recovery_rejects_forged_or_changed_provenance(tmp_path,monkeypatch,mutation):
    plan_ref,r,out,plan=fixtures(tmp_path,monkeypatch)
    if mutation=='forged_status': r['status']='PASS'
    elif mutation=='argv': r['process']['argv'][0]='/other/openroad'
    elif mutation=='lease':
        p=Path(r['lease']['path']);v=json.loads(p.read_text());v['cpu']='10';p.write_text(json.dumps(v));r['lease']=recovery.ref(p)
    elif mutation=='exit':r['process']['exitCode']=1
    elif mutation=='cleanup':r['process']['liveMembers']=[123]
    elif mutation=='changed_log':Path(r['nativeLog']['path']).write_text('forged')
    else:
        p=Path(r['result']['path']);v=json.loads(p.read_text())
        if mutation=='activity':v['activity']='PASS'
        elif mutation=='topology':v['topology']['insertedBuffers']=0
        else:v['typedPgInventoryDigest']='0'*64
        p.write_text(json.dumps(v));r['result']=recovery.ref(p)
        r['retainedFiles']=[r['result'],r['nativeLog']]
    with pytest.raises(ValueError):recovery.verify(plan_ref,write(out,'receipt.json',r))


def test_failed_checkpoint_must_be_in_retained_authenticated_inventory(tmp_path,monkeypatch):
    _,_,_,plan=fixtures(tmp_path,monkeypatch)
    p=Path(plan['failedReceipt']['path']);v=json.loads(p.read_text());v['retainedFiles'].remove(plan['checkpoint'])
    p.write_text(json.dumps(v));plan['failedReceipt']=recovery.ref(p)
    with pytest.raises(ValueError): recovery.validate_failed(plan)


def test_changed_checkpoint_rejected_even_when_request_is_unchanged(tmp_path,monkeypatch):
    _,_,_,plan=fixtures(tmp_path,monkeypatch)
    Path(plan['checkpoint']['path']).write_bytes(b'different checkpoint')
    with pytest.raises(ValueError):recovery.validate_failed(plan)
