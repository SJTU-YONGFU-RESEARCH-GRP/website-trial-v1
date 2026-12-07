"""Render fresh CTS from authenticated split-repair inputs; no native execution."""
import copy,json,os
from pathlib import Path
import repaired_cts_refloorplan_lineage_v1 as lineage
import repaired_cts_unit_recovery_v1 as recovery
import common_eda_units_v1 as recovery_units
import scoped_async_snapshot_v1 as recovery_snapshot
import scoped_async_runtime_v1 as recovery_scoped
import tap_reserved_cts_v4 as replay
import scoped_activity_reset_v2 as reset
from paired_physical_flow_v1 import checked,reference

RESET_RECEIPT = dict(path='/home/duhaochen/AI-Core-Workshop/evidence/acg-scoped-activity-reset-v2/equivalence-prepared-v1/attempt-1/receipt.json',sha256='6c46033be3a3d65b05b4821b518221ec7baa98eea000157c3effd8557f80a520')
LOADER_OBSERVATION = dict(path='/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/reset-loader-observation-v1.json',sha256='bde8dd9f57f61357eaae65c122d2fbcab18eb57fd2b413d5d58f050e068c4f66')
RESET_HELPER_SHA = 'd9f78ae9980c124c2ec98b84b46a80c8938f687b276b1b5be286e0d8976d9be6'

FIXTURE_BINARY = '/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad'
RUNTIME_BINARY = '/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/tools/openroad/bin/openroad'
BINARY_SHA = '42d8464c07170e3ec649c1b1c0840338dbe46993719574f3da798c6d5cae01fc'

def same_executable(a,b):
    checked(a); checked(b)
    return (str(Path(a['path']).resolve()) == FIXTURE_BINARY
            and str(Path(b['path']).resolve()) == RUNTIME_BINARY
            and a['sha256'] == b['sha256'] == BINARY_SHA)

def clean_loader_environment(env):
    return not any(k.startswith('LD_') or k in ('TCL_LIBRARY','TCLLIBPATH','PYTHONHOME') for k in env)

def verify_reset(executable):
    if not clean_loader_environment(os.environ):
        raise ValueError('loader or Tcl library override invalidates reset fixture context')
    evidence=json.loads(checked(RESET_RECEIPT).read_text())
    if (evidence.get('status')!='TINY_NATIVE_RESET_EQUIVALENCE_PASS' or evidence.get('returnCode')!=0
        or evidence.get('groupEmpty') is not True or evidence.get('diagnosticOnly') is not True
        or evidence.get('eligibleForFlow') is not False or evidence.get('eligibleForPpa') is not False):
        raise ValueError('activity reset native equivalence unavailable')
    plan=json.loads(checked(evidence['plan']).read_text());checked(evidence['lease'])
    loader=json.loads(checked(LOADER_OBSERVATION).read_text())
    if loader.get('fixture')!=plan['executable'] or loader.get('runtime')!=executable or loader.get('status')!='HOST_LOADER_OBSERVATION':
        raise ValueError('reset fixture loader observation differs')
    for ref in loader['dependencies']: checked(ref)
    helper=reference(Path(reset.__file__).resolve())
    if (helper['sha256']!=RESET_HELPER_SHA or helper not in plan['refs'] or not same_executable(plan['executable'],executable)):
        raise ValueError('activity reset helper/runtime differs from actual fixture')
    for ref in plan['refs']+evidence['refs']: checked(ref)
    checked(plan['executable'])
    return dict(helper=helper,receipt=RESET_RECEIPT,plan=evidence['plan'],scope='tiny native pin-level equivalence under clean loader and Tcl environment',
                loaderContext=dict(fixtureBinary=plan['executable'],runtimeBinary=executable,
                observation=LOADER_OBSERVATION))

def prepare_recovery(request_ref, receipt_ref, failed_request, failed_receipt, failed_log, branch, output):
    if branch != "treatment": raise ValueError("recovery is treatment-only")
    proof=recovery.verify(request_ref,receipt_ref,failed_request,failed_receipt,failed_log)
    if branch not in ('reference','treatment'): raise ValueError('invalid branch')
    verified,effective = proof['verifiedRepair'],proof['effective']
    reset_evidence=verify_reset(effective['openroad'])
    original=json.loads(checked(effective['replayPlan']).read_text())
    replay.validate_replay_plan(original)
    source=effective['branches'][branch]
    # Only the repaired checkpoint and explicitly authenticated effective library
    # may differ from the earlier replay. Keep its common CTS/RC policy intact.
    old=original['branches'][branch]
    for name in ('roles','allowedMasters','lefs','additionalLefs'):
        if source[name] != old[name]: raise ValueError('repaired CTS branch policy differs: '+name)
    plan=copy.deepcopy(original)
    target=plan['branches'][branch]
    for name in ('roles','allowedMasters','lefs','additionalLefs','library','manifest'):
        target[name]=source[name]
    target['placedOdb']=verified['branches'][branch]['checkpoint']
    # The reservation is an authenticated repair input and carries its full
    # fixed-tap ledger. The authenticated enriched view supplies the renderer's
    # expected local path, without changing the retained original.
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    reservation=source['renderReservation']
    (out/'tap-reservation.json').write_text(json.dumps(reservation,indent=2)+'\n')
    if plan != proof['exactTreatmentRenderPlan']: raise ValueError('unit evidence does not bind exact treatment plan')
    # Scope the evidence-based guard to this one identical render; always restore
    # the original guard, including when rendering fails.
    original_guard=recovery_units.validate_policy
    def checked_recovery_guard(candidate):
        expected=copy.deepcopy(plan)
        actual_manifest=candidate['branches']['treatment']['manifest']
        original_manifest=plan['branches']['treatment']['manifest']
        original_policy=json.loads(checked(original_manifest['activity']['policy']).read_text())
        execution_policy=json.loads(checked(actual_manifest['activity']['policy']).read_text())
        helpers=execution_policy['helpers']
        derived=recovery_snapshot.rebind_helpers(original_policy,helpers)
        if derived != execution_policy or derived != recovery_scoped.policy_payload(original_policy['sourceMapping'],helpers):
            raise ValueError('scoped helper rebind differs')
        manifest=copy.deepcopy(original_manifest);manifest['activity']['policy']=actual_manifest['activity']['policy']
        if actual_manifest != manifest: raise ValueError('scoped manifest differs')
        expected['branches']['treatment']['manifest']=manifest
        if candidate != expected: raise ValueError('unexpected plan in unit recovery render')
        return candidate['commonPolicy']['commandUnits']
    try:
        recovery_units.validate_policy=checked_recovery_guard
        script,scope,caps=replay.replay_cts_text(plan,branch,out,reservation)
    finally:
        recovery_units.validate_policy=original_guard
    script=reset.optimize_hook(script)
    (out/'cts.tcl').write_text(script)
    result=dict(recoveryEvidence=dict(failedRequest=failed_request,failedReceipt=failed_receipt,failedLog=failed_log),schemaVersion='acg.repaired-cts-preparation-recovery.v1',status='PREPARED_NOT_EXECUTED',
        branch=branch,repairRequest=request_ref,repairReceipt=receipt_ref,
        repairedCheckpoint=target['placedOdb'],library=target['library'],
        reservation=source['reservation'],renderedScript=reference(out/'cts.tcl'),
        renderedReservation=reference(out/'tap-reservation.json'),scopedReport=scope,
        inputCapInventory=caps,activityReset=reset_evidence,commonPolicy=original['commonPolicy'],setRC=original['setRC'],
        eligibleForFlow=False,eligibleForPpa=False)
    (out/'preparation.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result
