"""Authenticate completed structural v3 continuation, preserving v2 timeout."""
import json,math
from pathlib import Path
import common_prects_data_repair_v3 as repair
import common_prects_data_repair_v1 as base
import repair_insertion_recovery_v1 as recovery
import common_eda_units_v1 as units
from repaired_cts_lineage_v1 import canonical
checked=repair.checked

def read(ref):return json.loads(checked(ref).read_text())

def verify(request_ref,receipt_ref):
    req=read(request_ref);effective=repair.recheck(req)
    recovered=read(req['recoveredResult'])  # repair.recheck authenticated the recovery and exact result
    receipt=read(receipt_ref)
    if (receipt.get('schemaVersion')!=repair.SCHEMA or receipt.get('status')!='PAIRED_SCOPED_STRUCTURAL_REPAIR_RECOVERED'
        or receipt.get('request')!=request_ref or receipt.get('recoveryPlan')!=req['recoveryPlan']
        or receipt.get('recoveryReceipt')!=req['recoveryReceipt'] or receipt.get('inputsUnchanged') is not True
        or receipt.get('activity')!=repair.POLICY['activity'] or receipt.get('power')!='UNAVAILABLE'
        or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False
        or not isinstance(receipt.get('elapsedSeconds'),(int,float)) or not math.isfinite(receipt['elapsedSeconds'])
        or not 0<=receipt['elapsedSeconds']<=repair.BOUNDS['wallSeconds']
        or set(receipt.get('branches',{}))!={'reference','treatment'}):
        raise ValueError('completed paired recovered structural repair required')
    lease=read(receipt['lease']);repair.verify_lease(request_ref,receipt['lease'],Path(receipt_ref['path']).parent,{lease['cpu']})
    for ref in receipt['retainedFiles']:checked(ref)
    output={};rc=[]
    for branch in ('reference','treatment'):
        entry=receipt['branches'][branch];b=effective['branches'][branch]
        stages=('place',) if branch=='reference' else ('insert','place')
        if entry.get('status')!='SCOPED_STRUCTURAL_REPAIR' or set(entry.get('stages',{}))!=set(stages):raise ValueError('recovered branch incomplete')
        if branch=='reference':
            if entry.get('recoveredInsertion')!=req['recoveryReceipt']:raise ValueError('reference recovered seal mismatch')
            insertion=recovered;prior=req['recoveryReceipt'];insertion_after=read(recovered['after'])
        else:insertion=prior=insertion_after=None
        for stage in stages:
            item=entry['stages'][stage];seal=read(item['seal']);actual=read(item['result']);work=Path(item['result']['path']).parent
            if seal!={k:v for k,v in item.items() if k!='seal'}:raise ValueError('stage seal differs')
            expected='COMPLETED_INSERTION_ONLY' if stage=='insert' else 'SCOPED_STRUCTURAL_REPAIR'
            if (item.get('status')!=expected or item.get('request')!=request_ref or item.get('branch')!=branch
                or item.get('stage')!=stage or item.get('activity')!=repair.POLICY['activity'] or item.get('power')!='UNAVAILABLE'):
                raise ValueError('stage receipt identity mismatch')
            process=item['process'];limit=180 if stage=='insert' else 900
            if (process.get('exitCode')!=0 or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]
                or not isinstance(process.get('elapsedSeconds'),(int,float)) or not math.isfinite(process['elapsedSeconds'])
                or not 0<=process['elapsedSeconds']<=limit+3
                or process.get('argv')!=repair.stage_argv(req,request_ref,branch,stage,work,prior)):
                raise ValueError('stage process/cleanup differs')
            log=checked(item['nativeLog']).read_text()
            if repair.validate_stage(req,request_ref,branch,stage,work,log,actual)!=expected or actual['checkpoint']!=item['checkpoint']:
                raise ValueError('stage output differs')
            if canonical(units.verify(log))!=canonical(item['commandUnitsReadback']):raise ValueError('actual unit readback differs')
            before,after=read(actual['before']),read(actual['after'])
            repair.preserve_original_pg(before,after)
            if stage=='insert':
                if actual.get('sourceCheckpoint')!=b['placedCheckpoint'] or actual.get('insertionSeal') is not None:raise ValueError('insertion source differs')
                repair.verify_insertion(request_ref,branch,item['seal'])
                topology=base.audit_topology(before,after,b['roles']['cts_buffer'][0],b['roles']['cts_buffer'][1],set(b['allowedMasters']))
                insertion=actual;insertion_after=after;prior=item['seal']
            else:
                if actual.get('sourceCheckpoint')!=insertion['checkpoint'] or actual.get('insertionSeal')!=prior or before!=insertion_after:
                    raise ValueError('placement must consume exact authenticated insertion')
                topology=repair.placement_identity(before,after)
                for name in ('physicalDef','mappedVerilog'):checked(actual[name])
                if actual.get('electricalObservation')!='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE' or not isinstance(actual.get('finalGeometry'),dict):
                    raise ValueError('structural-only geometry scope differs')
                if entry.get('result')!=item['result'] or entry.get('checkpoint')!=item['checkpoint']:raise ValueError('branch output differs')
                rc.append(item['commandUnitsReadback']['finalWireRcSi'])
                output[branch]=dict(checkpoint=item['checkpoint'],result=item['result'],library=b['library'],
                    reservation=b['reservation'],instances=len(after['instances']),sourceCheckpoint=b['placedCheckpoint'])
            if canonical(topology)!=canonical(actual['topology']):raise ValueError('actual topology differs')
    units.compare(*rc)
    return dict(status='PAIRED_REPAIR_AUTHENTICATED_FOR_FRESH_CTS_ONLY',request=request_ref,receipt=receipt_ref,
        branches=output,activity='UNAVAILABLE_UNTIL_FRESH_CTS',eligibleForFlow=False,eligibleForPpa=False),effective
