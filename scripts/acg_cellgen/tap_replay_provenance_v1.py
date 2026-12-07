"""Authenticate the actual tap-reservation/placement/CTS replay, not flow admission."""
import json
from pathlib import Path
from paired_split_pdn_handoff_v1 import checked,sha
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import measured_characterization_v1 as measured
import tap_reserved_cts_v1 as replay
import tap_reservation_v2 as taps

def verify(plan_ref,receipt_ref,branch):
 if branch not in ('reference','treatment'):raise ValueError('invalid branch')
 plan=json.loads(checked(plan_ref).read_text());receipt=json.loads(checked(receipt_ref).read_text())
 if plan.get('schemaVersion')!='acg.tap-reserved-cts-diagnostic.v1' or plan.get('publishPpa') is not False:raise ValueError('wrong plan')
 if receipt.get('status')!='SOURCE_DRIVEN_TAP_POLICY_STRUCTURAL_CTS_ONLY' or receipt.get('plan')!=plan_ref or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False:raise ValueError('missing completed replay receipt')
 checked(receipt['lease'])
 for r in measured.references(plan):checked(r)
 sources={Path(x['path']).name:x for x in plan['sources']}
 for mod in (units,scoped,measured,replay,taps):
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
  if 'ACG_CTS_DIAGNOSTIC_COMPLETE' not in log:raise ValueError('missing replay completion')
  for r in measured.references(lineage):checked(r)
  checked(item['checkpoint'])
  actual_units=units.verify(log);actual_scoped=scoped.readback(log,lineage['scopedReport'])
  if actual_units!=item['commandUnitsReadback'] or actual_scoped!=item['scopedReadback']:raise ValueError('native readback mismatch')
  records[name]=(lineage,actual_units)
 units.compare(records['reference'][1]['finalWireRcSi'],records['treatment'][1]['finalWireRcSi'])
 return {'schema':'acg.tap-replay-verified.v1','branch':branch,'plan':plan_ref,'receipt':receipt_ref,'lineage':receipt['branches'][branch]['lineage'],'checkpoint':receipt['branches'][branch]['checkpoint'],'eligibleForFlow':False,'eligibleForPpa':False}
