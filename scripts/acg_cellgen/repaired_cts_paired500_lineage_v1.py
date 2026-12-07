"""Authenticate exact V4 insertion and V5 paired legalized placement for fresh CTS."""
import json, math
from pathlib import Path
import common_prects_data_repair_v5 as repair
import common_eda_units_v1 as units
from repaired_cts_lineage_v1 import canonical
checked=repair.checked

def read(ref): return json.loads(checked(ref).read_text())

def verify(request_ref, receipt_ref):
    req=read(request_ref)
    effective=repair.recheck(req)
    if any(repair.POLICY.get(k)!=v for k,v in dict(maxTransitionNs=0.5,maxCapacitancePf=0.04,maxFanout=20).items()):
        raise ValueError('matched 500 ps policy required')
    receipt=read(receipt_ref)
    if (receipt.get('schemaVersion')!=repair.SCHEMA or receipt.get('status')!='PAIRED_SCOPED_STRUCTURAL_REPAIR_V4_INSERTIONS'
        or receipt.get('request')!=request_ref or receipt.get('inputsUnchanged') is not True
        or receipt.get('activity')!=repair.POLICY['activity'] or receipt.get('power')!=repair.POLICY['power']
        or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False
        or not isinstance(receipt.get('elapsedSeconds'),(int,float)) or not math.isfinite(receipt['elapsedSeconds'])
        or not 0<=receipt['elapsedSeconds']<=repair.BOUNDS['wallSeconds']
        or set(receipt.get('branches',{}))!={'reference','treatment'}):
        raise ValueError('completed paired V4 insertion and V5 placement required')
    lease=read(receipt['lease'])
    repair.verify_lease(request_ref,receipt['lease'],Path(receipt_ref['path']).parent,{lease['cpu']})
    for ref in receipt['retainedFiles']: checked(ref)
    prior=read(req['insertionReceipt']); output={}; rc=[]
    for branch in ('reference','treatment'):
        item=receipt['branches'][branch]; b=effective['branches'][branch]
        if (item.get('status')!='SCOPED_STRUCTURAL_REPAIR' or item.get('request')!=request_ref
            or item.get('branch')!=branch or item.get('stage')!='place'):
            raise ValueError('placement branch identity differs')
        seal=read(item['seal'])
        if seal!={k:v for k,v in item.items() if k!='seal'}: raise ValueError('placement seal differs')
        actual=read(item['result']); work=Path(item['result']['path']).parent
        insertion_seal=prior['branches'][branch]['seal']
        insertion=repair.insertion_input(request_ref,branch,insertion_seal)
        process=item['process']
        if (process.get('exitCode')!=0 or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]
            or not isinstance(process.get('elapsedSeconds'),(int,float)) or not math.isfinite(process['elapsedSeconds'])
            or not 0<=process['elapsedSeconds']<=903
            or process.get('argv')!=repair.stage_argv(req,request_ref,branch,'place',work,insertion_seal)):
            raise ValueError('placement process/cleanup differs')
        log=checked(item['nativeLog']).read_text()
        if repair.validate_stage(req,request_ref,branch,work,log,actual)!=actual or actual['checkpoint']!=item['checkpoint']:
            raise ValueError('placement output differs')
        if (actual.get('sourceCheckpoint')!=insertion['checkpoint'] or actual.get('insertionSeal')!=insertion_seal
            or actual.get('electricalObservation')!='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE'
            or not isinstance(actual.get('finalGeometry'),dict)):
            raise ValueError('exact insertion and structural-only scope required')
        before,after=read(actual['before']),read(actual['after'])
        repair.preserve_original_pg(before,after)
        if canonical(repair.placement_identity(before,after))!=canonical(actual['topology']): raise ValueError('placement topology differs')
        if canonical(units.verify(log))!=canonical(item['commandUnitsReadback']): raise ValueError('unit readback differs')
        rc.append(item['commandUnitsReadback']['finalWireRcSi'])
        output[branch]=dict(checkpoint=item['checkpoint'],result=item['result'],library=b['library'],
            reservation=b['reservation'],instances=len(after['instances']),sourceCheckpoint=actual['sourceCheckpoint'])
    units.compare(*rc)
    return dict(status='PAIRED_REPAIR_AUTHENTICATED_FOR_FRESH_CTS_ONLY',request=request_ref,receipt=receipt_ref,
        branches=output,activity='UNAVAILABLE_UNTIL_FRESH_CTS',eligibleForFlow=False,eligibleForPpa=False),effective
