"""Prospective fresh-CTS runner for a completed paired structural repair.

Preparation and execution are separate. A fresh exact scheduler lease is always
required for execution; no generation occurs merely by preparing a request.
"""
import json,os,time,math
from pathlib import Path
import repaired_area_placement_v2 as repair
import repaired_cts_refloorplan_lineage_v1 as lineage
import repaired_cts_prepare_v3 as prep
import repaired_cts_native_v3 as native
import scoped_activity_reset_v2 as reset
import cts_checkpoint_v2 as cts
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import tap_scoped_activity_v1 as activity
from paired_physical_flow_v1 import checked,reference

BOUNDS=dict(branchNativeSeconds=900,cleanupSeconds=4,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True)
def valid_elapsed(value, maximum):
    return type(value) in (int,float) and math.isfinite(value) and 0 <= value <= maximum

def closure():
    paths={r['path'] for r in repair.closure()}
    paths.update(str(Path(m.__file__).resolve()) for m in (repair,lineage,prep,native,cts,units,scoped,activity,reset))
    paths.add(str(Path(__file__).resolve()))
    paths.add(str(Path(lineage.canonical.__code__.co_filename).resolve()))
    return [reference(Path(p)) for p in sorted(paths)]

def prepare(request_ref,receipt_ref,output):
    verified,effective=lineage.verify(request_ref,receipt_ref)
    reset_evidence=prep.verify_reset(effective['openroad'])
    request=dict(schemaVersion='acg.repaired-cts-request.v3',status='PREPARED_ONLY',
        repairRequest=request_ref,repairReceipt=receipt_ref,verifiedRepair=verified,
        openroad=effective['openroad'],activityReset=reset_evidence,bounds=BOUNDS,sources=closure(),
        eligibleForFlow=False,eligibleForPpa=False)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=False)
    path.write_text(json.dumps(request,indent=2,allow_nan=False)+'\n')
    return reference(path)

def check(request_ref):
    request=json.loads(checked(request_ref).read_text())
    if (request.get('schemaVersion')!='acg.repaired-cts-request.v3' or request.get('status')!='PREPARED_ONLY'
        or request.get('bounds')!=BOUNDS or request.get('sources')!=closure()
        or request.get('eligibleForFlow') is not False or request.get('eligibleForPpa') is not False):
        raise ValueError('CTS request policy, scope or source closure differs')
    verified,effective=lineage.verify(request['repairRequest'],request['repairReceipt'])
    if request.get('verifiedRepair')!=verified or request.get('openroad')!=effective['openroad'] or request.get('activityReset')!=prep.verify_reset(effective['openroad']):
        raise ValueError('CTS request is not bound to actual paired repair')
    return request,effective

def verify_lease(request_ref,lease_ref,output):
    lease=json.loads(checked(lease_ref).read_text())
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-cts-v3',
        plan=request_ref,planSha256=request_ref['sha256'],output=str(Path(output).resolve()),
        threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=4,
        wallSeconds=2100,maxSeconds=2100,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()):
        raise ValueError('CTS lease task/outputs/budget differ')
    if type(lease.get('cpu')) is not int or set(os.sched_getaffinity(0))!={lease['cpu']}:
        raise ValueError('CTS singleton affinity differs')
    return lease

def execute(request_ref,lease_ref,output):
    start=time.monotonic()
    request,effective=check(request_ref);verify_lease(request_ref,lease_ref,output)
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    result=dict(status='FAILED',request=request_ref,lease=lease_ref,branches={},eligibleForFlow=False,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
            check(request_ref)
            remaining=BOUNDS['wallSeconds']-4-(time.monotonic()-start)
            if remaining<=4: raise TimeoutError('CTS total deadline')
            work=out/branch;log=out/(branch+'.log');process={}
            item=dict(status='FAILED',process=process);result['branches'][branch]=item
            argv=[request['openroad']['path'],'-no_init','-exit','-python',str(Path(native.__file__).resolve()),'native',
                request['repairRequest']['path'],request['repairRequest']['sha256'],
                request['repairReceipt']['path'],request['repairReceipt']['sha256'],branch,str(work)]
            cts.run_native(argv,log,min(900,remaining-4),process)
            actual=json.loads((work/'lineage.json').read_text());text=log.read_text()
            if (actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('branch')!=branch
                or actual.get('sourceCheckpoint')!=request['verifiedRepair']['branches'][branch]['checkpoint']
                or actual.get('library')!=effective['branches'][branch]['library']
                or text.count('ACG_REPAIRED_CTS_SERIALIZED')!=1):raise ValueError('native fresh CTS identity differs')
            reservation=json.loads(checked(effective['branches'][branch]['reservation']).read_text())
            item.update(status='STRUCTURAL_CTS_ONLY',lineage=reference(work/'lineage.json'),
                checkpoint=actual['checkpoint'],nativeLog=reference(log),
                commandUnitsReadback=units.verify(text),
                scopedReadback=scoped.readback(text,actual['scopedReport']),
                reservedTapScopeReadback=activity.verify(text,reservation))
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],
                      result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_REPAIRED_STRUCTURAL_CTS_ONLY'
    except BaseException as e:
        result['error']=type(e).__name__+': '+str(e);raise
    finally:
        try: check(request_ref);checked(lease_ref);result['inputsUnchanged']=True
        except BaseException as e: result.update(status='FAILED',inputsUnchanged=False,rehashError=str(e))
        result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>BOUNDS['wallSeconds']:result.update(status='FAILED',deadlineExceeded=True)
        (out/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status']!='PAIRED_REPAIRED_STRUCTURAL_CTS_ONLY':raise RuntimeError('fresh CTS integrity failed')
    return result

def verify(request_ref,receipt_ref):
    request,effective=check(request_ref)
    receipt=json.loads(checked(receipt_ref).read_text())
    if (receipt.get('status')!='PAIRED_REPAIRED_STRUCTURAL_CTS_ONLY' or receipt.get('request')!=request_ref
        or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False
        or receipt.get('eligibleForPpa') is not False or not valid_elapsed(receipt.get('elapsedSeconds'),2100)
        or set(receipt.get('branches',{}))!={'reference','treatment'}):
        raise ValueError('completed paired fresh CTS required')
    lease=json.loads(checked(receipt['lease']).read_text())
    out=Path(receipt_ref['path']).parent
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-cts-v3',plan=request_ref,
        planSha256=request_ref['sha256'],output=str(out.resolve()),threads=1,serialCalls=2,
        nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=4,wallSeconds=2100,maxSeconds=2100,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()):raise ValueError('CTS historical lease mismatch')
    canonical=lineage.canonical;rc=[];outputs={}
    for branch in ('reference','treatment'):
        item=receipt['branches'][branch];process=item['process'];work=out/branch
        argv=[request['openroad']['path'],'-no_init','-exit','-python',str(Path(native.__file__).resolve()),'native',
            request['repairRequest']['path'],request['repairRequest']['sha256'],request['repairReceipt']['path'],request['repairReceipt']['sha256'],branch,str(work)]
        if (item.get('status')!='STRUCTURAL_CTS_ONLY' or process.get('exitCode')!=0
            or process.get('groupAbsent') is not True or process.get('liveMembers')!=[] or process.get('argv')!=argv
            or not valid_elapsed(process.get('elapsedSeconds'),904)):
            raise ValueError('actual fresh CTS execution/cleanup mismatch')
        actual=json.loads(checked(item['lineage']).read_text());b=effective['branches'][branch]
        if (actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('branch')!=branch
            or actual.get('repairRequest')!=request['repairRequest'] or actual.get('repairReceipt')!=request['repairReceipt']
            or actual.get('sourceCheckpoint')!=request['verifiedRepair']['branches'][branch]['checkpoint']
            or actual.get('library')!=b['library'] or item.get('checkpoint')!=actual.get('checkpoint')
            or actual.get('reservation')!=b['reservation'] or actual.get('eligibleForFlow') is not False
            or actual.get('eligibleForPpa') is not False):raise ValueError('actual fresh CTS lineage mismatch')
        for key in ('preparation','checkpoint','finalDef','finalVerilog','observation','script'):checked(actual[key])
        rendered=json.loads(checked(actual['preparation']).read_text())
        if (rendered.get('status')!='PREPARED_NOT_EXECUTED' or rendered.get('branch')!=branch
            or rendered.get('repairRequest')!=request['repairRequest'] or rendered.get('repairReceipt')!=request['repairReceipt']
            or rendered.get('repairedCheckpoint')!=actual['sourceCheckpoint'] or rendered.get('library')!=actual['library']
            or rendered.get('reservation')!=actual['reservation'] or rendered.get('renderedScript')!=actual['script']
            or rendered.get('activityReset')!=request['activityReset']
            or rendered.get('scopedReport')!=actual['scopedReport'] or rendered.get('inputCapInventory')!=actual['inputCapInventory']):
            raise ValueError('fresh CTS rendered inputs differ')
        checked(rendered['renderedReservation'])
        if json.loads(checked(rendered['renderedReservation']).read_text())!=b['renderReservation']:raise ValueError('rendered tap reservation differs')
        log=checked(item['nativeLog']).read_text();reservation=json.loads(checked(b['reservation']).read_text())
        if (log.count('ACG_REPAIRED_CTS_SERIALIZED')!=1 or canonical(units.verify(log))!=canonical(item['commandUnitsReadback'])
            or canonical(scoped.readback(log,actual['scopedReport']))!=canonical(item['scopedReadback'])
            or canonical(activity.verify(log,reservation))!=canonical(item['reservedTapScopeReadback'])):
            raise ValueError('actual fresh CTS log readback mismatch')
        rc.append(item['commandUnitsReadback']['finalWireRcSi']);outputs[branch]=actual
    units.compare(*rc)
    return request,effective,outputs
