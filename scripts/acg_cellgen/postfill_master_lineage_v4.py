"""Derive pre-fill permitted masters from authenticated fresh tap/CTS replay.

This helper does not authenticate later filler insertion or authorize a flow.
"""
import json
from paired_split_pdn_handoff_v1 import checked
import tap_replay_provenance_v4 as replay

def derive(plan_ref, receipt_ref, branch):
    verified = replay.verify(plan_ref, receipt_ref, branch)
    plan = json.loads(checked(plan_ref).read_text())
    lineage = json.loads(checked(verified['lineage']).read_text())
    selected = plan['branches'][branch]['allowedMasters']
    if (not isinstance(selected, list) or not selected or
        any(not isinstance(x, str) or not x for x in selected) or
        len(selected) != len(set(selected))):
        raise ValueError('invalid authenticated selected master list')
    allowed = set(selected)
    reservation = json.loads(checked(lineage['reservation']).read_text())
    if reservation.get('plan') is not None:
        master = reservation.get('actualTapMaster', {}).get('name')
        if not isinstance(master, str) or not master or master != plan['branches'][branch]['tapMaster']:
            raise ValueError('actual tap master differs from authenticated policy')
        allowed.add(master)
    return {'schema': 'acg.prefill-master-lineage.v1', 'branch': branch,
            'verifiedReplay': verified, 'allowedMasters': sorted(allowed),
            'fillerInsertionAuthenticated': False, 'eligibleForFlow': False}
