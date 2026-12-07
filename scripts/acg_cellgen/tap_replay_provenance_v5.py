"""Authenticate the actual tap-reservation/placement/CTS replay, not flow admission."""
import json,copy
from pathlib import Path
from paired_split_pdn_handoff_v1 import checked,sha
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import measured_characterization_v1 as measured
import tap_reserved_cts_v4 as replay
import tap_scoped_activity_v1 as activity
import checked_tcl_eval_v1 as checked_tcl
import scoped_async_snapshot_v1 as snapshot
import tap_reservation_v2 as taps

def validate_rebind(report, manifest, snapshot_root):
 proof=report.get('snapshotRebind',{})
 if proof.get('schemaVersion')!='acg.scoped-helper-snapshot-rebind.v1' or proof.get('byteIdenticalHelpers') is not True or proof.get('scientificPolicyUnchanged') is not True or proof.get('originalPolicy')!=manifest['activity']['policy']:
  raise ValueError('scoped policy rebind proof missing')
 original=json.loads(checked(proof['originalPolicy']).read_text());derived=json.loads(checked(proof['executionPolicy']).read_text())
 if original!=scoped.policy_payload(original['sourceMapping'],original['helpers']) or proof.get('sourceHelpers')!=original['helpers']:
  raise ValueError('scoped original policy mismatch')
 targets=proof.get('executionHelpers');expected=snapshot.rebind_helpers(original,targets)
 if derived!=expected or derived!=scoped.policy_payload(original['sourceMapping'],targets):raise ValueError('scoped execution policy mismatch')
 semantic=copy.deepcopy(original);semantic.pop('helpers')
 if proof.get('semanticDigest')!=scoped.digest(semantic) or report.get('policyRef')!=proof['executionPolicy']:raise ValueError('scoped policy semantic mismatch')
 root=Path(snapshot_root).resolve()
 if [x['path'] for x in targets]!=[str(root/name) for name in scoped.HELPERS]:raise ValueError('scoped helper snapshot path mismatch')

def validate_activity(log,reservation_ref,report,observed):
 reservation=json.loads(checked(reservation_ref).read_text())
 actual=activity.verify(log,reservation);declared=report.get('reservedTapActivityExclusion')
 if reservation.get('plan') is None:
  if declared is not None:raise ValueError('unexpected reserved tap scope exclusion')
 elif declared!={'schemaVersion':'acg.reserved-tap-activity-exclusion.v1','count':len(reservation['plan']['insertions']),'reservation':reservation_ref}:raise ValueError('reserved tap scope ledger mismatch')
 if observed!=actual:raise ValueError('reserved tap scope readback mismatch')
 return actual

def validate_seed(seed):
 if seed.get('mode')!=replay.PLACEMENT_POLICY['initialization'] or type(seed.get('count')) is not int or seed['count']<=0 or seed.get('coordinatesAndStatusPreserved') is not True or not isinstance(seed.get('originalPlacedSeedDigest'),str) or len(seed['originalPlacedSeedDigest'])!=64 or any(c not in '0123456789abcdef' for c in seed['originalPlacedSeedDigest']):raise ValueError('invalid warm-start seed evidence')

def same_json_value(actual, recorded):
 return json.loads(json.dumps(actual))==recorded

def verify(plan_ref,receipt_ref,branch):
 if branch not in ('reference','treatment'):raise ValueError('invalid branch')
 plan=json.loads(checked(plan_ref).read_text());receipt=json.loads(checked(receipt_ref).read_text())
 if plan.get('schemaVersion')!='acg.tap-reserved-cts-diagnostic.v1' or plan.get('publishPpa') is not False:raise ValueError('wrong plan')
 if receipt.get('status')!='SOURCE_DRIVEN_TAP_POLICY_STRUCTURAL_CTS_ONLY' or receipt.get('plan')!=plan_ref or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False:raise ValueError('missing completed replay receipt')
 checked(receipt['lease'])
 for r in measured.references(plan):checked(r)
 sources={Path(x['path']).name:x for x in plan['sources']}
 for mod in (units,scoped,measured,replay,taps,snapshot,activity,checked_tcl):
  expected=sources.get(Path(mod.__file__).name)
  if expected is None or sha(mod.__file__)!=expected['sha256']:raise ValueError('unbound verification helper')
 for r in receipt.get('retainedFiles',[]):checked(r)
 policy=receipt.get('commonPolicyCheck',{})
 if replay.validate_replay_plan(plan)!=policy:raise ValueError('replay plan policy check mismatch')
 if policy.get('status')!='COMMON_POLICY_AND_RETAINED_CTS_SETTINGS_EXACT' or policy.get('policyDigest')!=plan['tapPolicyDigest'] or policy.get('commonCtsSettingsDigest')!=plan['commonCtsSettingsDigest']:raise ValueError('replay policy mismatch')
 root=Path(receipt_ref['path']).parent
 records={}
 for name in ('reference','treatment'):
  item=receipt['branches'][name];proc=item['process'];lineage_ref=item['lineage'];lineage=json.loads(checked(lineage_ref).read_text());log=checked(item['nativeLog']).read_text()
  wanted=[plan['openroad']['path'],'-no_init','-exit','-python',plan['native']['path'],plan_ref['path'],name,str(root/name)]
  if item.get('status')!='STRUCTURAL_CTS_ONLY' or proc.get('argv')!=wanted or proc.get('exitCode')!=0 or proc.get('groupAbsent') is not True or proc.get('liveMembers') not in ([],None):raise ValueError('replay native process failed')
  if lineage_ref['path']!=str(root/name/'lineage.json') or lineage.get('schemaVersion')!='acg.tap-reserved-cts-lineage.v1' or lineage.get('status')!='STRUCTURAL_CTS_ONLY' or lineage.get('branch')!=name or lineage.get('policyDigest')!=plan['tapPolicyDigest'] or lineage.get('commonCtsSettingsDigest')!=plan['commonCtsSettingsDigest'] or lineage.get('checkpoint')!=item['checkpoint']:raise ValueError('replay lineage mismatch')
  if (lineage.get('originalPlaced')!=plan['branches'][name]['placedOdb'] or lineage.get('contactCatalog')!=plan['contactCatalog'] or lineage.get('providerMode')!=plan['branches'][name]['expectedProviderMode'] or lineage.get('originalPlacementSignalIdentityUnchanged') is not True or lineage.get('eligibleForFlow') is not False or lineage.get('eligibleForPpa') is not False):raise ValueError('original replay lineage differs')
  if lineage.get('placementPolicy')!=plan['placementPolicy'] or lineage.get('placementPolicyDigest')!=plan['placementPolicyDigest']:raise ValueError('warm-start placement policy mismatch')
  validate_seed(json.loads(checked(lineage['placementSeed']).read_text()))
  if 'ACG_CTS_DIAGNOSTIC_COMPLETE' not in log:raise ValueError('missing replay completion')
  for r in measured.references(lineage):checked(r)
  checked(item['checkpoint'])
  validate_rebind(lineage['scopedReport'],plan['branches'][name]['manifest'],Path(sources['scoped_async_runtime_v1.py']['path']).parent)
  validate_activity(log,lineage['reservation'],lineage['scopedReport'],item.get('reservedTapScopeReadback'))
  actual_units=units.verify(log);actual_scoped=scoped.readback(log,lineage['scopedReport'])
  if actual_units!=item['commandUnitsReadback'] or not same_json_value(actual_scoped,item['scopedReadback']):raise ValueError('native readback mismatch')
  records[name]=(lineage,actual_units)
 units.compare(records['reference'][1]['finalWireRcSi'],records['treatment'][1]['finalWireRcSi'])
 return {'schema':'acg.tap-replay-verified.v4','branch':branch,'plan':plan_ref,'receipt':receipt_ref,'lineage':receipt['branches'][branch]['lineage'],'checkpoint':receipt['branches'][branch]['checkpoint'],'eligibleForFlow':False,'eligibleForPpa':False}
