"""Render fresh CTS from authenticated split-repair inputs; no native execution."""
import copy,json
from pathlib import Path
import repaired_cts_paired500_lineage_v1 as lineage
import tap_reserved_cts_v4 as replay
import scoped_activity_reset_v2 as reset
from paired_physical_flow_v1 import checked,reference

RESET_RECEIPT = dict(path='/home/duhaochen/AI-Core-Workshop/evidence/acg-scoped-activity-reset-v2/equivalence-prepared-v1/attempt-1/receipt.json',sha256='6c46033be3a3d65b05b4821b518221ec7baa98eea000157c3effd8557f80a520')
RESET_HELPER_SHA = 'd9f78ae9980c124c2ec98b84b46a80c8938f687b276b1b5be286e0d8976d9be6'

def verify_reset(executable):
    evidence=json.loads(checked(RESET_RECEIPT).read_text())
    if (evidence.get('status')!='TINY_NATIVE_RESET_EQUIVALENCE_PASS' or evidence.get('returnCode')!=0
        or evidence.get('groupEmpty') is not True or evidence.get('diagnosticOnly') is not True
        or evidence.get('eligibleForFlow') is not False or evidence.get('eligibleForPpa') is not False):
        raise ValueError('activity reset native equivalence unavailable')
    plan=json.loads(checked(evidence['plan']).read_text());checked(evidence['lease'])
    helper=reference(Path(reset.__file__).resolve())
    if (helper['sha256']!=RESET_HELPER_SHA or helper not in plan['refs'] or plan.get('executable')!=executable):
        raise ValueError('activity reset helper/runtime differs from actual fixture')
    for ref in plan['refs']+evidence['refs']: checked(ref)
    checked(plan['executable'])
    return dict(helper=helper,receipt=RESET_RECEIPT,plan=evidence['plan'],scope='tiny native pin-level equivalence')

def prepare(request_ref, receipt_ref, branch, output):
    if branch not in ('reference','treatment'): raise ValueError('invalid branch')
    verified,effective = lineage.verify(request_ref,receipt_ref)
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
    # fixed-tap ledger. A byte-for-byte copy supplies the existing renderer's
    # expected local path, without changing the retained original.
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    reservation=json.loads(checked(source['reservation']).read_text())
    (out/'tap-reservation.json').write_bytes(checked(source['reservation']).read_bytes())
    script,scope,caps=replay.replay_cts_text(plan,branch,out,reservation)
    script=reset.optimize_hook(script)
    (out/'cts.tcl').write_text(script)
    result=dict(schemaVersion='acg.repaired-cts-preparation.v2',status='PREPARED_NOT_EXECUTED',
        branch=branch,repairRequest=request_ref,repairReceipt=receipt_ref,
        repairedCheckpoint=target['placedOdb'],library=target['library'],
        reservation=source['reservation'],renderedScript=reference(out/'cts.tcl'),
        renderedReservation=reference(out/'tap-reservation.json'),scopedReport=scope,
        inputCapInventory=caps,activityReset=reset_evidence,commonPolicy=original['commonPolicy'],setRC=original['setRC'],
        eligibleForFlow=False,eligibleForPpa=False)
    (out/'preparation.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    return result
