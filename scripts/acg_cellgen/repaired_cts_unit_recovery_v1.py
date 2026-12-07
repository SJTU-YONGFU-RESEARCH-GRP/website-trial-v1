"""Authenticate normalized units from actual paired repaired placement.

This is recovery evidence, not a replacement legacy installed-probe receipt.
"""
import copy, json
import repaired_cts_refloorplan_lineage_v1 as lineage
import repaired_cts_runner_v3 as runner
import repaired_area_placement_v2 as placement
import tap_reserved_cts_v4 as replay
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import tap_scoped_activity_v1 as activity
from paired_physical_flow_v1 import checked


def verify(repair_request, repair_receipt, failed_request, failed_receipt, failed_log):
    old, effective = runner.check(failed_request)
    verified=old['verifiedRepair']
    if old['repairRequest'] != repair_request or old['repairReceipt'] != repair_receipt:
        raise ValueError('repair ancestry or effective policy differs')
    failure = json.loads(checked(failed_receipt).read_text())
    if (failure.get('status') != 'FAILED' or failure.get('request') != failed_request
        or failure.get('inputsUnchanged') is not True or failure.get('eligibleForFlow') is not False
        or failure.get('eligibleForPpa') is not False or set(failure.get('branches',{})) != {'reference','treatment'}
        or failure.get('error') != 'RuntimeError: native CTS exit 1'):
        raise ValueError('exact retained library-binding failure required')
    if (__import__('pathlib').Path(failed_log['path']) != __import__('pathlib').Path(failed_receipt['path']).parent/'treatment.log'
        or 'ValueError: installed unit probe library differs' not in checked(failed_log).read_text()):raise ValueError('exact treatment failure log required')
    lease=json.loads(checked(failure['lease']).read_text())
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-cts-v3',plan=failed_request,
        planSha256=failed_request['sha256'],output=str(__import__('pathlib').Path(failed_receipt['path']).parent.resolve()),
        threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=4,
        wallSeconds=2100,maxSeconds=2100,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()):raise ValueError('original CTS lease differs')
    if not runner.valid_elapsed(failure.get('elapsedSeconds'),2100):raise ValueError('original CTS deadline differs')
    failed=failure['branches']['treatment']; failed_process=failed.get('process',{})
    failed_argv=[old['openroad']['path'],'-no_init','-exit','-python',str(__import__('pathlib').Path(runner.native.__file__).resolve()),'native',repair_request['path'],repair_request['sha256'],repair_receipt['path'],repair_receipt['sha256'],'treatment',str(__import__('pathlib').Path(failed_receipt['path']).parent/'treatment')]
    if (failed.get('status')!='FAILED' or failed_process.get('argv')!=failed_argv or failed_process.get('exitCode')!=1 or failed_process.get('groupAbsent') is not True
        or failed_process.get('liveMembers')!=[] or not runner.valid_elapsed(failed_process.get('elapsedSeconds'),904)):
        raise ValueError('original treatment failure/cleanup differs')
    # Placement.verify independently authenticates process, each source library,
    # source closure, logs, three normalized readbacks and matched wire RC.
    if effective['openroad'] != old['openroad']:
        raise ValueError('actual placement tool differs from CTS')
    ref = failure['branches']['reference']; proc = ref['process']
    out = __import__('pathlib').Path(failed_receipt['path']).parent
    argv = [old['openroad']['path'],'-no_init','-exit','-python',str(__import__('pathlib').Path(runner.native.__file__).resolve()),'native',repair_request['path'],repair_request['sha256'],repair_receipt['path'],repair_receipt['sha256'],'reference',str(out/'reference')]
    if (ref.get('status')!='STRUCTURAL_CTS_ONLY' or proc.get('argv')!=argv or proc.get('exitCode')!=0
        or proc.get('groupAbsent') is not True or proc.get('liveMembers')!=[] or not runner.valid_elapsed(proc.get('elapsedSeconds'),904)):
        raise ValueError('reference actual execution differs')
    actual=json.loads(checked(ref['lineage']).read_text()); branch=effective['branches']['reference']
    if (actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('branch')!='reference'
        or actual.get('repairRequest')!=repair_request or actual.get('repairReceipt')!=repair_receipt
        or actual.get('sourceCheckpoint')!=verified['branches']['reference']['checkpoint']
        or actual.get('library')!=branch['library'] or actual.get('reservation')!=branch['reservation']
        or ref.get('checkpoint')!=actual.get('checkpoint') or actual.get('eligibleForFlow') is not False
        or actual.get('eligibleForPpa') is not False):raise ValueError('reference lineage differs')
    for key in ('preparation','checkpoint','finalDef','finalVerilog','observation','script'):checked(actual[key])
    prepared=json.loads(checked(actual['preparation']).read_text())
    if (prepared.get('status')!='PREPARED_NOT_EXECUTED' or prepared.get('branch')!='reference'
        or prepared.get('repairRequest')!=repair_request or prepared.get('repairReceipt')!=repair_receipt
        or prepared.get('repairedCheckpoint')!=actual['sourceCheckpoint'] or prepared.get('library')!=actual['library']
        or prepared.get('renderedScript')!=actual['script'] or prepared.get('reservation')!=actual['reservation']
        or prepared.get('activityReset')!=old['activityReset'] or prepared.get('scopedReport')!=actual['scopedReport']
        or prepared.get('inputCapInventory')!=actual['inputCapInventory']):raise ValueError('reference preparation differs')
    checked(prepared['renderedReservation'])
    if json.loads(checked(prepared['renderedReservation']).read_text())!=branch['renderReservation']:raise ValueError('reference reservation differs')
    text=checked(ref['nativeLog']).read_text(); reservation=json.loads(checked(branch['reservation']).read_text()); canonical=lineage.canonical
    if (text.count('ACG_REPAIRED_CTS_SERIALIZED')!=1 or canonical(units.verify(text))!=canonical(ref['commandUnitsReadback'])
        or canonical(scoped.readback(text,actual['scopedReport']))!=canonical(ref['scopedReadback'])
        or canonical(activity.verify(text,reservation))!=canonical(ref['reservedTapScopeReadback'])):
        raise ValueError('reference actual readback differs')
    original=json.loads(checked(effective['replayPlan']).read_text());replay.validate_replay_plan(original)
    plan=copy.deepcopy(original)
    for name in ('roles','allowedMasters','lefs','additionalLefs','library','manifest'):
        plan['branches']['treatment'][name]=effective['branches']['treatment'][name]
    plan['branches']['treatment']['placedOdb']=verified['branches']['treatment']['checkpoint']
    return dict(status='REFERENCE_CTS_AND_ACTUAL_PLACEMENT_UNITS_AUTHENTICATED', reference=ref, verifiedRepair=verified, effective=effective,
        treatmentCheckpoint=verified['branches']['treatment']['checkpoint'], treatmentLibrary=effective['branches']['treatment']['library'],
        treatmentReservation=effective['branches']['treatment']['reservation'], treatmentRenderedReservation=effective['branches']['treatment']['renderReservation'],
        exactTreatmentRenderPlan=plan, eligibleForFlow=False,eligibleForPpa=False)
