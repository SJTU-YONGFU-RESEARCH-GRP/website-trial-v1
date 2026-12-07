"""Authenticate paired split repair before preparing fresh structural CTS.

This is a read-only derivative: it never upgrades structural evidence to flow or
PPA eligibility, and never treats a prepared request as an executed repair.
"""
import json, math
from pathlib import Path
import common_prects_data_repair_v2 as repair
import common_prects_data_repair_v1 as base
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import tap_scoped_activity_v1 as activity

checked = repair.checked

def read(ref):
    return json.loads(checked(ref).read_text())

def canonical(value):
    return json.loads(json.dumps(value, allow_nan=False, sort_keys=True))

def verify(request_ref, receipt_ref):
    request = read(request_ref)
    effective = repair.recheck(request)
    receipt = read(receipt_ref)
    if (receipt.get('status') != 'PAIRED_SCOPED_STRUCTURAL_REPAIR'
        or receipt.get('request') != request_ref or receipt.get('inputsUnchanged') is not True
        or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False
        or not isinstance(receipt.get('elapsedSeconds'), (int,float)) or not math.isfinite(receipt['elapsedSeconds'])
        or not 0 <= receipt['elapsedSeconds'] <= repair.BOUNDS['wallSeconds']
        or set(receipt.get('branches', {})) != {'reference', 'treatment'}):
        raise ValueError('completed paired structural repair required')
    lease = read(receipt['lease'])
    repair.verify_lease(request_ref, receipt['lease'], Path(receipt_ref['path']).parent, {lease['cpu']})
    for ref in receipt['retainedFiles']:
        checked(ref)
    summary = {}
    rc = []
    for branch in ('reference', 'treatment'):
        entry = receipt['branches'][branch]
        if entry.get('status') != 'SCOPED_STRUCTURAL_REPAIR' or set(entry.get('stages', {})) != {'insert','place'}:
            raise ValueError('both completed branch stages required')
        b = effective['branches'][branch]
        reservation = read(b['reservation'])
        prior = None
        for stage in ('insert','place'):
            item = entry['stages'][stage]
            expected = 'COMPLETED_INSERTION_ONLY' if stage == 'insert' else 'SCOPED_STRUCTURAL_REPAIR'
            seal = read(item['seal'])
            if seal != {k:v for k,v in item.items() if k != 'seal'}:
                raise ValueError('stage seal differs from paired receipt')
            if (item.get('status') != expected or item.get('request') != request_ref
                or item.get('branch') != branch or item.get('stage') != stage):
                raise ValueError('stage identity mismatch')
            result = read(item['result'])
            process = item['process']
            work = Path(item['result']['path']).parent
            if (process.get('exitCode') != 0 or process.get('groupAbsent') is not True
                or not isinstance(process.get('elapsedSeconds'), (int,float)) or not math.isfinite(process['elapsedSeconds'])
                or not 0 <= process['elapsedSeconds'] <= (120 if stage == 'insert' else 900) + 3
                or process.get('liveMembers') != []
                or process.get('argv') != repair.stage_argv(request, request_ref, branch, stage, work, prior)):
                raise ValueError('native invocation or cleanup mismatch')
            if (result.get('status') != expected or result.get('request') != request_ref
                or result.get('branch') != branch or result.get('stage') != stage
                or result.get('policyDigest') != request['policyDigest']
                or result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False
                or result.get('legalPlacement') is not (stage == 'place')
                or item['checkpoint'] != result['checkpoint']):
                raise ValueError('stage result identity/scope mismatch')
            for name in ('checkpoint','before','after'): checked(result[name])
            before, after = read(result['before']), read(result['after'])
            if stage == 'insert':
                if result.get('sourceCheckpoint') != b['placedCheckpoint'] or result.get('insertionSeal') is not None:
                    raise ValueError('insertion source mismatch')
                repair.verify_insertion(request_ref, branch, item['seal'])
                topology = base.audit_topology(before, after, b['roles']['cts_buffer'][0], b['roles']['cts_buffer'][1], set(b['allowedMasters']))
            else:
                if result.get('sourceCheckpoint') != insertion['checkpoint'] or result.get('insertionSeal') != prior or before != insertion_after:
                    raise ValueError('placement is not derived from sealed insertion')
                topology = repair.placement_identity(before, after)
                for name in ('physicalDef','mappedVerilog','observation'): checked(result[name])
                if not isinstance(result.get('finalGeometry'), dict): raise ValueError('actual placement geometry missing')
            if canonical(topology) != canonical(result['topology']): raise ValueError('topology evidence differs')
            log = checked(item['nativeLog']).read_text()
            marker = 'ACG_REPAIR_INSERTION_SERIALIZED' if stage == 'insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED'
            if log.count(marker) != 1: raise ValueError('native serialization marker mismatch')
            if canonical(units.verify(log)) != canonical(item['commandUnitsReadback']) or canonical(scoped.readback(log,b['scopedReport'])) != canonical(item['scopedReadback']) or canonical(activity.verify(log,reservation)) != canonical(item['reservedTapScopeReadback']):
                raise ValueError('actual native log readback mismatch')
            if stage == 'insert':
                insertion, insertion_after = result, after
                prior = item['seal']
            else:
                if entry.get('result') != item['result'] or entry.get('checkpoint') != item['checkpoint']:
                    raise ValueError('branch result mismatch')
                rc.append(item['commandUnitsReadback']['finalWireRcSi'])
                summary[branch] = dict(checkpoint=item['checkpoint'], result=item['result'],
                    library=b['library'], reservation=b['reservation'],
                    instances=len(after['instances']), sourceCheckpoint=b['placedCheckpoint'])
    units.compare(*rc)
    return dict(status='PAIRED_REPAIR_AUTHENTICATED_FOR_FRESH_CTS_ONLY', request=request_ref,
        receipt=receipt_ref, branches=summary, eligibleForFlow=False, eligibleForPpa=False), effective
