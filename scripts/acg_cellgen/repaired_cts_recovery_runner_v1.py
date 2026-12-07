"""Treatment-only diagnostic continuation from authenticated retained reference."""
import json, math, os, time
from pathlib import Path
import repaired_cts_unit_recovery_v1 as evidence
import repaired_cts_runner_v3 as old
import repaired_cts_native_recovery_v1 as native
import repaired_cts_prepare_recovery_v1 as prep
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import tap_scoped_activity_v1 as activity
import cts_checkpoint_v2 as cts
from paired_physical_flow_v1 import checked, reference

BOUNDS=dict(nativeSeconds=900,cleanupSeconds=4,wallSeconds=1500,threads=1,noRetry=True)
def closure():
    refs={r['path']:r for r in old.closure()}
    for module in (evidence,native,prep):
        ref=reference(Path(module.__file__).resolve());refs[ref['path']]=ref
    ref=reference(Path(__file__).resolve());refs[ref['path']]=ref
    return [refs[k] for k in sorted(refs)]

def check(request_ref):
    r=json.loads(checked(request_ref).read_text())
    if (r.get('schemaVersion')!='acg.repaired-cts-recovery-request.v1' or r.get('status')!='PREPARED_ONLY'
        or r.get('bounds')!=BOUNDS or r.get('sources')!=closure() or r.get('eligibleForFlow') is not False
        or r.get('eligibleForPpa') is not False):raise ValueError('recovery policy or closure differs')
    proof=evidence.verify(r['repairRequest'],r['repairReceipt'],r['failedRequest'],r['failedReceipt'],r['failedLog'])
    if proof!=r['verifiedEvidence']:raise ValueError('recovery evidence changed')
    return r,proof

def prepare(repair_request,repair_receipt,failed_request,failed_receipt,failed_log,output):
    proof=evidence.verify(repair_request,repair_receipt,failed_request,failed_receipt,failed_log)
    r=dict(schemaVersion='acg.repaired-cts-recovery-request.v1',status='PREPARED_ONLY',
      repairRequest=repair_request,repairReceipt=repair_receipt,failedRequest=failed_request,failedReceipt=failed_receipt,
      failedLog=failed_log,verifiedEvidence=proof,bounds=BOUNDS,sources=closure(),eligibleForFlow=False,eligibleForPpa=False)
    p=Path(output);p.parent.mkdir(parents=True,exist_ok=False);p.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
    return reference(p)

def execute(request_ref,lease_ref,output):
    start=time.monotonic();r,proof=check(request_ref);lease=json.loads(checked(lease_ref).read_text());out=Path(output)
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-cts-treatment-recovery-v1',plan=request_ref,
      planSha256=request_ref['sha256'],output=str(out.resolve()),threads=1,serialCalls=1,nativeSecondsPerCall=[900],
      cleanupSecondsPerCall=4,wallSeconds=1500,maxSeconds=1500,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()) or type(lease.get('cpu')) is not int or set(os.sched_getaffinity(0))!={lease['cpu']}:
        raise ValueError('recovery lease or affinity differs')
    remaining=1500-(time.monotonic()-start)-4
    if remaining<=4:raise TimeoutError('recovery host preflight exhausted wall budget')
    out.mkdir(parents=True,exist_ok=False); work=out/'treatment';log=out/'treatment.log';process={}
    result=dict(status='FAILED',request=request_ref,lease=lease_ref,reference=proof['reference'],process=process,eligibleForFlow=False,eligibleForPpa=False)
    try:
        args=[proof['exactTreatmentRenderPlan']['openroad']['path'],'-no_init','-exit','-python',str(Path(native.__file__).resolve()),'native']
        for key in ('repairRequest','repairReceipt','failedRequest','failedReceipt','failedLog'):args.extend([r[key]['path'],r[key]['sha256']])
        args.extend(['treatment',str(work)])
        cts.run_native(args,log,min(900,remaining-4),process)
        actual=json.loads((work/'lineage.json').read_text());text=log.read_text()
        if (actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('branch')!='treatment'
            or actual.get('sourceCheckpoint')!=proof['treatmentCheckpoint'] or actual.get('library')!=proof['treatmentLibrary']
            or text.count('ACG_REPAIRED_CTS_SERIALIZED')!=1):raise ValueError('recovery native lineage differs')
        reservation=json.loads(checked(actual['reservation']).read_text())
        observed=units.verify(text);units.compare(proof['reference']['commandUnitsReadback']['finalWireRcSi'],observed['finalWireRcSi'])
        result.update(status='RECOVERED_PAIRED_STRUCTURAL_CTS_DIAGNOSTIC_ONLY',lineage=reference(work/'lineage.json'),
          checkpoint=actual['checkpoint'],nativeLog=reference(log),commandUnitsReadback=observed,
          scopedReadback=scoped.readback(text,actual['scopedReport']),reservedTapScopeReadback=activity.verify(text,reservation))
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error);raise
    finally:
        try:check(request_ref);checked(lease_ref);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>1500:result.update(status='FAILED',deadlineExceeded=True)
        (out/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result

def normalized_paths(value, scratch_dir, actual_dir):
    if isinstance(value,str): return value.replace(str(scratch_dir),str(actual_dir))
    if isinstance(value,list): return [normalized_paths(x,scratch_dir,actual_dir) for x in value]
    if isinstance(value,dict): return {k:normalized_paths(v,scratch_dir,actual_dir) for k,v in value.items()}
    return value

def check_regenerated_metadata(regenerated, actual, scratch_dir, actual_dir):
    for name in ('scopedReport','inputCapInventory'):
        if normalized_paths(regenerated[name],scratch_dir,actual_dir)!=actual[name]:
            raise ValueError('recovery regenerated '+name+' differs')

def check_rendered(actual_reservation, expected_reservation, new_text, actual_text, scratch_dir, actual_dir):
    if actual_reservation != expected_reservation:raise ValueError('recovery rendered reservation differs')
    if new_text.replace(str(scratch_dir),str(actual_dir)) != actual_text:raise ValueError('recovery rendered CTS script differs')

def verify(request_ref,receipt_ref):
    r,proof=check(request_ref); result=json.loads(checked(receipt_ref).read_text());out=Path(receipt_ref['path']).parent
    if (result.get('status')!='RECOVERED_PAIRED_STRUCTURAL_CTS_DIAGNOSTIC_ONLY' or result.get('request')!=request_ref
        or result.get('reference')!=proof['reference'] or result.get('inputsUnchanged') is not True
        or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False
        or not old.valid_elapsed(result.get('elapsedSeconds'),1500)):raise ValueError('completed recovery receipt required')
    lease=json.loads(checked(result['lease']).read_text())
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-cts-treatment-recovery-v1',plan=request_ref,
      planSha256=request_ref['sha256'],output=str(out.resolve()),threads=1,serialCalls=1,nativeSecondsPerCall=[900],
      cleanupSecondsPerCall=4,wallSeconds=1500,maxSeconds=1500,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()):raise ValueError('recovery lease differs')
    args=[proof['exactTreatmentRenderPlan']['openroad']['path'],'-no_init','-exit','-python',str(Path(native.__file__).resolve()),'native']
    for key in ('repairRequest','repairReceipt','failedRequest','failedReceipt','failedLog'):args.extend([r[key]['path'],r[key]['sha256']])
    args.extend(['treatment',str(out/'treatment')]);process=result['process']
    if (process.get('argv')!=args or process.get('exitCode')!=0 or process.get('groupAbsent') is not True
        or process.get('liveMembers')!=[] or not old.valid_elapsed(process.get('elapsedSeconds'),904)):
        raise ValueError('recovery actual process differs')
    actual=json.loads(checked(result['lineage']).read_text())
    if (actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('branch')!='treatment'
        or actual.get('repairRequest')!=r['repairRequest'] or actual.get('repairReceipt')!=r['repairReceipt']
        or actual.get('sourceCheckpoint')!=proof['treatmentCheckpoint'] or actual.get('library')!=proof['treatmentLibrary']
        or actual.get('reservation')!=proof['treatmentReservation'] or actual.get('checkpoint')!=result.get('checkpoint') or actual.get('eligibleForFlow') is not False
        or actual.get('eligibleForPpa') is not False):raise ValueError('recovery treatment lineage differs')
    for key in ('preparation','checkpoint','finalDef','finalVerilog','observation','script'):checked(actual[key])
    rendered=json.loads(checked(actual['preparation']).read_text())
    if (rendered.get('schemaVersion')!='acg.repaired-cts-preparation-recovery.v1' or rendered.get('status')!='PREPARED_NOT_EXECUTED' or rendered.get('branch')!='treatment'
        or rendered.get('repairRequest')!=r['repairRequest'] or rendered.get('repairReceipt')!=r['repairReceipt']
        or rendered.get('reservation')!=proof['treatmentReservation'] or rendered.get('activityReset')!=old.prep.verify_reset(proof['exactTreatmentRenderPlan']['openroad'])
        or rendered.get('repairedCheckpoint')!=actual['sourceCheckpoint'] or rendered.get('library')!=actual['library']
        or rendered.get('renderedScript')!=actual['script'] or rendered.get('scopedReport')!=actual['scopedReport']
        or rendered.get('inputCapInventory')!=actual['inputCapInventory']
        or rendered.get('recoveryEvidence')!=dict(failedRequest=r['failedRequest'],failedReceipt=r['failedReceipt'],failedLog=r['failedLog'])):
        raise ValueError('recovery rendered lineage differs')
    rendered_reservation=json.loads(checked(rendered['renderedReservation']).read_text())
    # Independently regenerate the complete CTS Tcl from authenticated inputs.
    # Only the fresh scratch directory prefix differs from the actual work dir.
    import tempfile
    with tempfile.TemporaryDirectory(prefix='acg-cts-recovery-render-') as scratch:
        rerender_dir=Path(scratch)/'treatment'
        regenerated=prep.prepare_recovery(r['repairRequest'],r['repairReceipt'],r['failedRequest'],r['failedReceipt'],r['failedLog'],'treatment',rerender_dir)
        new_text=checked(regenerated['renderedScript']).read_text()
        actual_text=checked(actual['script']).read_text()
        check_rendered(rendered_reservation,proof['treatmentRenderedReservation'],new_text,actual_text,rerender_dir,out/'treatment')
        check_regenerated_metadata(regenerated,actual,rerender_dir,out/'treatment')
    log=checked(result['nativeLog']).read_text();reservation=json.loads(checked(actual['reservation']).read_text());canonical=evidence.lineage.canonical
    if (log.count('ACG_REPAIRED_CTS_SERIALIZED')!=1 or canonical(units.verify(log))!=canonical(result['commandUnitsReadback'])
        or canonical(scoped.readback(log,actual['scopedReport']))!=canonical(result['scopedReadback'])
        or canonical(activity.verify(log,reservation))!=canonical(result['reservedTapScopeReadback'])):
        raise ValueError('recovery native readback differs')
    units.compare(proof['reference']['commandUnitsReadback']['finalWireRcSi'],result['commandUnitsReadback']['finalWireRcSi'])
    return dict(status='RECOVERED_PAIRED_STRUCTURAL_CTS_DIAGNOSTIC_ONLY',reference=proof['reference'],treatment=actual,
                eligibleForFlow=False,eligibleForPpa=False)
