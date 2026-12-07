"""Additive source-driven tap reservation → timing-off placement → CTS diagnostic."""
import json,time,copy,math
import scoped_async_snapshot_v1 as snapshot
import checked_tcl_eval_v1 as tcl
import tap_scoped_activity_v1 as activity
from pathlib import Path
import cts_checkpoint_v2 as cts
import tap_reservation_v2 as taps
import common_eda_units_v1 as units
from paired_physical_flow_v1 import checked,reference
from physical_bringup_placement import geometry,audit_geometry,placement_density

PLACEMENT_POLICY = dict(algorithm='timing-off-full-gpl-warmstart-then-diamond-v1',
 initialization='retain-existing-placed-movable-coordinates-and-status',forceCenter=False,
 density='physical_bringup_placement.placement_density(actual-uniform-lower,actual-occupation)',
 densityBranchDerived=True,seed=0,padding=0,diamondMaxDisplacementUm=[516,272],commonFormula=True,
 incremental=False,skipInitialPlace=False,skipNesterovPlace=False)

def warmstart_inventory(block):
 seeds=[]
 for inst in block.getInsts():
  if inst.isFixed():continue
  if not inst.isPlaced():raise ValueError('warm-start requires original placed movable instance')
  seeds.append(dict(name=inst.getName(),master=inst.getMaster().getName(),
   location=list(inst.getLocation()),orientation=str(inst.getOrient()),status=str(inst.getPlacementStatus())))
 if not seeds:raise ValueError('warm-start has no placed movable instances')
 seeds.sort(key=lambda x:x['name'])
 return dict(mode=PLACEMENT_POLICY['initialization'],count=len(seeds),
             originalPlacedSeedDigest=taps.digest(seeds),coordinatesAndStatusPreserved=True)

def placement_commands(density):
 if type(density) not in (int,float) or not math.isfinite(density) or not 0<density<1:
  raise ValueError('invalid placement density')
 return ['global_placement -density '+format(density,'.12g')+' -pad_left 0 -pad_right 0 -random_seed 0',
  'set_placement_padding -global -left 0 -right 0',
  'detailed_placement -use_diamond_legalizer -max_displacement {516 272}','check_placement -verbose']

def validate_replay_plan(plan):
 if plan.get('placementPolicy')!=PLACEMENT_POLICY or plan.get('placementPolicyDigest')!=taps.digest(PLACEMENT_POLICY):raise ValueError('common warm-start placement policy differs')
 if plan.get('schemaVersion')!='acg.tap-reserved-cts-diagnostic.v1' or plan.get('publishPpa') is not False:raise ValueError('diagnostic replay only')
 if plan.get('tapPolicy')!=taps.POLICY or plan.get('tapPolicyDigest')!=taps.digest(taps.POLICY):raise ValueError('tap policy differs')
 prior=json.loads(checked(plan['priorCtsPlan']).read_text());settings=json.loads(checked(plan['retainedCtsSettings']).read_text())
 expected=dict(commonPolicy=prior['commonPolicy'],setRC=prior['setRC'],observer=prior['observer'],branches={k:{n:b[n] for n in ('placedOdb','library','roles','allowedMasters','unavailableControlInputs','manifest')} for k,b in prior['branches'].items()})
 if settings!=expected or taps.digest(settings)!=plan['commonCtsSettingsDigest']:raise ValueError('retained CTS settings differ')
 policy=dict(plan['commonPolicy']);policy['externalTap']=prior['commonPolicy']['externalTap']
 if policy!=prior['commonPolicy'] or plan['setRC']!=prior['setRC'] or plan['observer']['sha256']!=prior['observer']['sha256']:raise ValueError('common CTS science changed')
 catalog=json.loads(checked(plan['contactCatalog']).read_text())
 for key,b in plan['branches'].items():
  for name in expected['branches'][key]:
   if b[name]!=expected['branches'][key][name]:raise ValueError('branch CTS science changed: '+name)
  if b['lefs']!=prior['branches'][key]['lefs']:raise ValueError('selected LEFs changed')
  if b['tapPolicyDigest']!=plan['tapPolicyDigest'] or taps.provider_mode(catalog,b['allowedMasters'])!=b['expectedProviderMode']:raise ValueError('source-driven provider policy differs')
 return dict(status='COMMON_POLICY_AND_RETAINED_CTS_SETTINGS_EXACT',policyDigest=plan['tapPolicyDigest'],commonCtsSettingsDigest=plan['commonCtsSettingsDigest'],placementPolicyDigest=plan['placementPolicyDigest'])

def tap_guard_tcl(plan):
 lines=[]
 for item in plan['insertions']:
  lines+=['set acg_t [ [ord::get_db_block] findInst '+cts.quote(item['name'])+' ]',
   'if {$acg_t eq "NULL" || [[$acg_t getMaster] getName] ne '+cts.quote(item['master'])+' || [$acg_t getOrient] ne "R0" || ![$acg_t isFixed]} {error "reserved tap identity/status differs"}',
   'set acg_b [$acg_t getBBox]',
   'if {[list [$acg_b xMin] [$acg_b yMin] [$acg_b xMax] [$acg_b yMax]] ne '+cts.quote(' '.join(map(str,item['bbox'])))+'} {error "reserved tap geometry changed"}']
  for pin,net in item['pg'].items():
   lines+=['set acg_p [$acg_t findITerm '+cts.quote(pin)+'];set acg_n [$acg_p getNet]',
    'if {$acg_n eq "NULL" || [$acg_n getName] ne '+cts.quote(net)+' || ![$acg_n isSpecial]} {error "reserved tap PG differs"}']
 return '\n'.join(lines)+'\n'

def replay_cts_text(plan,branch,output,reservation):
 b=plan['branches'][branch]
 execution,proof=snapshot.execution_manifest(b['manifest'],output)
 rendered=copy.deepcopy(plan);rendered['branches'][branch]['manifest']=execution
 text,report,caps=cts.render(rendered,branch,output)
 report['snapshotRebind']=proof
 original_hook=cts.scoped.hook(report)
 if text.count(original_hook)!=1:raise ValueError('exact original activity hook required')
 text=text.replace(original_hook,activity.hook(report,reservation))
 if reservation['plan'] is not None:report['reservedTapActivityExclusion']=dict(schemaVersion='acg.reserved-tap-activity-exclusion.v1',count=len(reservation['plan']['insertions']),reservation=reference(Path(output)/'tap-reservation.json'))
 load=cts.load_inputs_tcl(b)
 if not text.startswith(load):raise ValueError('CTS source read-order preimage differs')
 text=text[len(load):]
 lib=checked(b['library']).read_text()
 spec=cts.native_inventory(lib,[checked(r).read_text() for r in b['lefs']],b['allowedMasters'])
 original=cts.inventory_tcl(spec)
 if text.count(original)!=2:raise ValueError('CTS master guard preimage differs')
 if reservation['plan'] is not None:
  m=reservation['actualTapMaster'];spec[m['name']]={'sizeUm':[m['width']/reservation['dbu'],m['height']/reservation['dbu']],'pins':sorted(m['pg'])}
  text=text.replace(original,cts.inventory_tcl(spec)+tap_guard_tcl(reservation['plan']))
 if not text.endswith('exit\n'):raise ValueError('CTS completion preimage differs')
 return text[:-5],report,caps
def native(plan,branch,output):
 from openroad import Tech,Design
 import odb
 validate_replay_plan(plan)
 b=plan['branches'][branch];out=Path(output);out.mkdir(exist_ok=False)
 technology=Tech();design=Design(technology);design.readDb(checked(b['placedOdb']).as_posix())
 for ref in b['additionalLefs']:technology.readLef(str(checked(ref)))
 tcl.evaluate(design,'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library'])),out/'load-evaluation.json')
 tcl.evaluate(design,units.normalize_tcl('ACG_TAP_BEFORE_PLACEMENT'),out/'units-evaluation.json')
 block=design.getBlock();database=block.getDb();dbu=database.getTech().getDbUnitsPerMicron()
 catalog=json.loads(checked(plan['contactCatalog']).read_text())
 actual_masters={i.getMaster().getName() for i in block.getInsts()}
 if not actual_masters<=set(b['allowedMasters']):raise ValueError('unselected original master')
 before=taps.signal_identity(block)
 reserved=taps.prepare_native(block,database,catalog,b['allowedMasters'],b['tapMaster'])
 if reserved['providerMode']!=b['expectedProviderMode'] or reserved['policyDigest']!=plan['tapPolicyDigest']:raise ValueError('actual provider differs')
 reserved['dbu']=dbu
 if reserved['plan'] is not None:reserved['actualTapMaster']=taps.native_master(database,b['tapMaster'])
 (out/'tap-reservation.json').write_text(json.dumps(reserved,indent=2)+'\n')
 design.writeDb(str(out/'tap-reserved.odb'))
 # Full GPL starts from original placed movable coordinates; fixed new taps remain obstacles.
 seed_inventory=warmstart_inventory(block)
 (out/'placement-seed.json').write_text(json.dumps(seed_inventory,indent=2)+'\n')
 rows,instances,core=geometry(block)
 row_area=sum((r['bbox'][2]-r['bbox'][0])*(r['bbox'][3]-r['bbox'][1]) for r in rows)
 inst_area=sum((i['bbox'][2]-i['bbox'][0])*(i['bbox'][3]-i['bbox'][1]) for i in instances)
 lower=float(tcl.evaluate(design,'gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0',out/'density-evaluation.json'))
 density=placement_density(lower,inst_area/row_area)
 commands=placement_commands(density)
 phases=[]
 for command in commands:
  item=dict(command=command,status='RUNNING');phases.append(item)
  (out/'placement-phases.json').write_text(json.dumps(phases,indent=2)+'\n');start=time.monotonic()
  tcl.evaluate(design,command,out/('placement-evaluation-'+str(len(phases))+'.json'));item.update(status='PASS',elapsedSeconds=time.monotonic()-start)
  (out/'placement-phases.json').write_text(json.dumps(phases,indent=2)+'\n')
 if taps.signal_identity(block)!=before:raise ValueError('placement altered original signal identities')
 placement=audit_geometry(*geometry(block))
 if reserved['plan'] is not None:taps.audit_reservation(block,reserved['plan'])
 design.writeDb(str(out/'tap-placed.odb'));design.writeDef(str(out/'tap-placed.def'))
 text,scope,caps=replay_cts_text(plan,branch,out,reserved)
 script=out/'cts.tcl';script.write_text(text);tcl.evaluate(design,text,out/'cts-evaluation.json')
 final=taps.signal_identity(block);actual=audit_geometry(*geometry(block))
 if reserved['plan'] is not None:taps.audit_reservation(block,reserved['plan'])
 checkpoint=out/'4_cts.odb'
 for name in ('4_cts.odb','4_cts.def','4_cts.v','pins.tsv'):
  if not (out/name).is_file() or (out/name).stat().st_size==0:raise ValueError('missing completed CTS output: '+name)
 fresh=odb.dbDatabase.create();odb.read_db(fresh,str(checkpoint));reopened=fresh.getChip().getBlock()
 if taps.signal_identity(reopened)!=final:raise ValueError('serialized final signal identity differs')
 if audit_geometry(*geometry(reopened))!=actual:raise ValueError('serialized final physical audit differs')
 if reserved['plan'] is not None:taps.audit_reservation(reopened,reserved['plan'])
 result=dict(schemaVersion='acg.tap-reserved-cts-lineage.v1',status='STRUCTURAL_CTS_ONLY',branch=branch,
  originalPlaced=b['placedOdb'],commonCtsSettingsDigest=plan['commonCtsSettingsDigest'],contactCatalog=plan['contactCatalog'],policy=taps.POLICY,policyDigest=taps.digest(taps.POLICY),
  providerMode=reserved['providerMode'],reservation=reference(out/'tap-reservation.json'),
  reservedCheckpoint=reference(out/'tap-reserved.odb'),placedCheckpoint=reference(out/'tap-placed.odb'),
  placedDef=reference(out/'tap-placed.def'),placementAudit=placement,placementDensity=density,
  placementPolicy=PLACEMENT_POLICY,placementPolicyDigest=plan['placementPolicyDigest'],placementSeed=reference(out/'placement-seed.json'),
  placementCommands=commands,placementDensityDerivation=dict(algorithm='physical_bringup_placement.placement_density',uniformLowerBound=lower,instanceAreaDbu2=inst_area,rowAreaDbu2=row_area,occupation=inst_area/row_area,branchDerived=True),originalSignalIdentity=before,originalPlacementSignalIdentityUnchanged=True,
  finalSignalIdentity=final,finalGeometryAudit=actual,checkpoint=reference(checkpoint),
  finalDef=reference(out/'4_cts.def'),finalVerilog=reference(out/'4_cts.v'),observation=reference(out/'pins.tsv'),
  script=reference(script),scopedReport=scope,inputCapInventory=caps,
  sourceDrivenContactScope='Local contacts or realized external target grid; full-body distance/latchup not established',
  eligibleForFlow=False,eligibleForPpa=False)
 (out/'lineage.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result),flush=True)
 return result
