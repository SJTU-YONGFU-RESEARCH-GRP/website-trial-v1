"""Fresh current-run paired pre-CTS insertion adapter; no historical bootstrap.

Native insertion/audits are adapted from common_prects_data_repair_v4.native.
The preceding placement must be verified in THIS run. This produces unlegalized
structural checkpoints, not timing/domain/PPA admission. Existing floorplan v4
still requires legacy ancestry; a new current-run floorplan wrapper is needed.
No EDA is run by prepare/recheck. Native execution requires a fresh exact lease.
"""
import ast
import copy
import importlib
import json
import math
import os
import time
from pathlib import Path
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import common_prects_data_repair_v1 as base
import common_prects_data_repair_v4 as kernels
import repair_resize_semantics_v1 as semantics
from support_role_resolver import lef_blocks
from decimal import Decimal

SCHEMA = 'acg.fresh-pre-cts-repair.v2'
POLICY = dict(schemaVersion=SCHEMA, maxTransitionNs=0.5,
    maxCapacitancePf=0.04, maxFanout=20, resizing='source-proved equivalent selected-library master replacements only',
    insertedMasters='source-proved selected unconditional noninverting buffers only',
    fixedInstances='exact geometry/status/typed PG retained',
    initialization='verified fresh current-run initial-placement checkpoint only',
    activity='not applied; structural insertion only', power='not measured',
    legalization=False, eligibleForFlow=False, eligibleForPpa=False)
BOUNDS = dict(nativeSecondsPerCall=[180,180], cleanupSecondsPerCall=3,
    serialCalls=2, wallSeconds=600, threads=1, noRetry=True)
ref, checked, digest = proof.reference, proof.checked, proof.digest
def insertion_commands(liberty, allowed):
    # Fixed physical support masters may intentionally have no Liberty cell.
    # The insertion candidate whitelist is the exact selected logical subset.
    selected=set(semantics.library_cells(liberty))
    candidates=sorted(set(allowed)&selected)
    if not candidates: raise ValueError('no selected logical insertion candidates')
    return kernels.insertion_commands(liberty,candidates)
constraints_readback = kernels.constraints_readback
preserve_original_pg = kernels.preserve_original_pg
capacity_record = kernels.capacity_record


def audited_policy(before,after,b,capacity):
    """Source-bound structural proof and exact actual-capacity area reconciliation."""
    if len(b['lefs'])!=1 or b['additionalLefs']: raise ValueError('exact selected LEF required')
    cells=semantics.library_cells(checked(b['library']).read_text())
    macros=lef_blocks(checked(b['lefs'][0]).read_text(),'MACRO')
    rails={}
    for inst in before['instances'].values():
        for entry in inst['pg'].values():
            if entry['net'] is not None: rails.setdefault(entry['type'],set()).add(entry['net'])
    if set(rails)!={'POWER','GROUND'} or any(len(v)!=1 for v in rails.values()):
        raise ValueError('original authenticated supply rails ambiguous')
    rails={k:next(iter(v)) for k,v in rails.items()}
    if rails['POWER']==rails['GROUND']: raise ValueError('power and ground rails must differ')
    result=semantics.audit_repair(before,after,cells,macros,set(b['allowedMasters']),rails)
    dbu=capacity['dbuPerUm']
    if type(dbu) is not int or dbu<=0: raise ValueError('invalid native DBU')
    for key in ('rowAreaDbu2','instanceAreaDbu2','originalAreaDbu2','addedAreaDbu2'):
        if type(capacity.get(key)) is not int or (key != 'addedAreaDbu2' and capacity[key] <= 0):
            raise ValueError('invalid actual capacity scalar: '+key)
    if capacity['instanceAreaDbu2'] >= capacity['rowAreaDbu2']:
        raise ValueError('actual instance area exhausts or exceeds available row capacity')
    actual=capacity['instanceAreaDbu2']-capacity['originalAreaDbu2']
    expected=Decimal(result['resizeAreaDeltaUm2'])+sum(Decimal(x['totalAreaUm2']) for x in result['insertedByMaster'].values())
    if Decimal(actual)!=expected*dbu*dbu or actual!=capacity['addedAreaDbu2']:
        raise ValueError('actual resized and inserted area differs from capacity')
    result.update(policySchema='acg.repair-equivalent-replacement-policy.v1',
        expectedRails=rails, actualAreaIncreaseDbu2=actual,
        downstreamPgBindingRequired=True,eligibleForFlow=False,eligibleForPpa=False)
    return result

def read(r): return proof.read(r)


def closure():
    """Complete statically imported local helper bytes, rehashed on every call."""
    pending=[Path(__file__).resolve()]; seen=set(); root=Path(__file__).parent
    while pending:
        p=pending.pop().resolve()
        if p in seen: continue
        seen.add(p)
        for n in ast.walk(ast.parse(p.read_text())):
            names=([a.name.split('.')[0] for a in n.names] if isinstance(n,ast.Import)
                   else [n.module.split('.')[0]] if isinstance(n,ast.ImportFrom) and n.module else [])
            for name in names:
                q=root/(name+'.py')
                if q.is_file() and q.resolve() not in seen: pending.append(q)
    # Lazy upstream import must also be pinned, never inferred from a PASS flag.
    upstream=root/'fresh_initial_placement_v1.py'
    if not upstream.is_file(): raise NotImplementedError('fresh initial-placement producer is not available')
    if upstream.resolve() not in seen:
        raise ValueError('upstream producer must be a static local import in predecessor_evidence')
    return [ref(p) for p in sorted(seen)]


def context(stage_input):
    intent=read(stage_input)
    run,recipe,root=flow.context(intent['run'])
    previous=flow.predecessor(intent['run'],'repair')
    expected=flow.identity(intent['run'],'repair',previous)
    if intent!=expected or checked(stage_input)!=flow.stage_path(root,'repair')/'stage-input.json':
        raise ValueError('fresh repair stage identity/path differs')
    if previous is None: raise ValueError('fresh placement predecessor required')
    return intent,run,recipe,root


def predecessor_evidence(intent):
    # This authoritative coordinator verification must succeed for the current
    # run; no diagnostic receipt, user checkpoint or old recovery is accepted.
    prior=flow.verify_stage(intent['run'],'initial-placement')
    if prior!=read(intent['predecessor']): raise ValueError('predecessor changed')
    import fresh_initial_placement_v1 as upstream
    return upstream.repair_inputs(prior['producerRequest'],prior['producerReceipt'])


def checked_initial_reservation(root,branch,reservation):
    expected=flow.stage_path(root,'initial-placement')/'native'/branch/'reservation.json'
    if proof.owned(reservation,expected.parent)!=expected:
        raise ValueError('reservation is not the current branch initial placement artifact')


def validate_effective(effective,recipe,root):
    if set(effective)!={'openroad','setRC','branches'} or set(effective['branches'])!=set(proof.BRANCHES):
        raise ValueError('exact derived paired repair view required')
    if effective['openroad']!=proof.toolchain_openroad(recipe['common']) or effective['setRC']!=recipe['common']['rc']:
        raise ValueError('common runtime/RC differs')
    checked(effective['openroad']); checked(effective['setRC'])
    fields={'placedCheckpoint','reservation','library','lefs','additionalLefs','roles','allowedMasters','masterSpec','manifest'}
    for name in proof.BRANCHES:
        b=effective['branches'][name]; selected=recipe['branches'][name]
        if set(b)!=fields or b['library']!=selected['liberty'] or b['lefs']!=[selected['lef']] or b['additionalLefs']!=[]:
            raise ValueError('selected branch library/LEF or effective fields differ')
        if b['manifest']!={'renderedSdc':recipe['common']['sdc']}:
            raise ValueError('shared SDC differs')
        if not isinstance(b['roles'],dict) or len(b['roles'].get('cts_buffer',[]))!=2:
            raise ValueError('derived selected buffer role missing')
        if not b['allowedMasters'] or len(b['allowedMasters'])!=len(set(b['allowedMasters'])) or b['roles']['cts_buffer'][0] not in b['allowedMasters']:
            raise ValueError('selected master closure differs')
        proof.owned(b['placedCheckpoint'],flow.stage_path(root,'initial-placement')/'native'/name)
        checked_initial_reservation(root,name,b['reservation'])
        checked(b['library']); checked(selected['lef']); checked(b['manifest']['renderedSdc'])
    return effective


@proof.stage_verifier('repair')
def derived(stage_input):
    intent,run,recipe,root=context(stage_input)
    effective=validate_effective(predecessor_evidence(intent),recipe,root)
    return dict(schemaVersion=SCHEMA,status='PREPARED_FRESH_STRUCTURAL_INSERTION',
        stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],
        commonLockSha256=run['commonLockSha256'],predecessor=intent['predecessor'],
        effective=effective,openroad=effective['openroad'],policy=POLICY,policyDigest=digest(POLICY),
        bounds=BOUNDS,source=ref(__file__),sources=closure(),
        nativeRoot=str(flow.stage_path(root,'repair')/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    req=derived(stage_input)
    root=Path(req['nativeRoot']).parent
    if Path(output)!=root/'prepared'/'request.json': raise ValueError('exclusive repair request path differs')
    Path(output).parent.mkdir(exist_ok=False)
    flow.write_new(output,req)
    return ref(output)


@proof.stage_verifier('repair')
def recheck(req,deep=True):
    expected=derived(req['stageInput'])
    if req!=expected: raise ValueError('fresh predecessor/policy/source/request binding differs')
    return req['effective']


def render_restore(effective,branch):
    # Exact V4 command-unit/SDC/RC restore kernel; no legacy verifier invoked.
    return base.render_restore(effective,branch)


def stage_argv(req,request,branch,stage,work):
    if stage!='insert' or branch not in proof.BRANCHES: raise ValueError('unknown native stage')
    return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],
            'native',request['path'],request['sha256'],branch,stage,str(work)]


def repair_tap_inventory(reservation, database, taps):
    """Authenticate the serialized tap master against the loaded checkpoint."""
    plan = reservation.get('plan')
    if plan is None:
        return None
    saved = reservation.get('actualTapMaster')
    if not isinstance(saved, dict) or not isinstance(saved.get('name'), str):
        raise ValueError('authenticated tap master required')
    actual = taps.native_master(database, saved['name'])
    if actual != saved:
        raise ValueError('tap master differs from loaded checkpoint')
    dbu = database.getTech().getDbUnitsPerMicron()
    if isinstance(dbu, bool) or not isinstance(dbu, int) or dbu <= 0:
        raise ValueError('positive native technology DBU required')
    entries = plan.get('insertions') if isinstance(plan, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError('tap insertion ledger required')
    for entry in entries:
        box = entry.get('bbox', [])
        if (entry.get('master') != actual['name'] or entry.get('pg') != actual['pg']
            or not isinstance(box, list) or len(box) != 4
            or box[2]-box[0] != actual['width'] or box[3]-box[1] != actual['height']):
            raise ValueError('tap insertion differs from native master')
    return actual['name'], dict(sizeUm=[actual['width']/dbu, actual['height']/dbu], pins=sorted(actual['pg']))


def native(req_ref, branch, stage, output, insertion=None):
    from openroad import Tech, Design
    import odb
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    import tap_scoped_activity_v1 as activity
    from physical_bringup_placement import geometry, audit_geometry
    req = json.loads(checked(req_ref).read_text()); original = recheck(req)
    if branch not in ('reference','treatment') or stage != 'insert':
        raise ValueError('unknown branch/stage')
    b = original['branches'][branch]
    prior = None
    if stage == 'insert' and insertion is not None: raise ValueError('insertion cannot reuse stage')
    out = Path(output); out.mkdir(exist_ok=False)
    technology = Tech(); design = Design(technology)
    design.readDb(str(checked(prior['checkpoint'] if prior else b['placedCheckpoint'])))
    for item in b['additionalLefs']: technology.readLef(str(checked(item)))
    buffer = b['roles']['cts_buffer'][0]
    load = 'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library']))+'\n'
    load += 'set acg_buf [get_lib_cells '+cts.quote(buffer)+']\n'
    load += 'if {[llength $acg_buf]!=1 || ![get_property [lindex $acg_buf 0] is_buffer] || [get_property [lindex $acg_buf 0] dont_use]} {error "selected repair buffer unavailable"}\n'
    tcl.evaluate(design,load,out/'load-evaluation.json')
    tcl.evaluate(design,render_restore(original,branch),out/'restore-evaluation.json')
    block = design.getBlock()
    reservation = json.loads(checked(b['reservation']).read_text())
    spec = copy.deepcopy(b['masterSpec'])
    if reservation['plan'] is not None:
        tap_name, tap_spec = repair_tap_inventory(reservation, technology.getDB(), taps)
        spec[tap_name] = tap_spec
        taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'before-master-evaluation.json')
    before = base.snapshot(block)
    if prior and before != json.loads(checked(prior['after']).read_text()):
        raise ValueError('fresh insertion checkpoint differs from retained snapshot')
    (out/'before.json').write_text(json.dumps(before,indent=2)+'\n')
    stages = []
    def command(text, name):
        item = dict(name=name,command=text,status='RUNNING'); stages.append(item)
        path=out/'phases.json'; path.write_text(json.dumps(stages,indent=2)+'\n')
        start=time.monotonic()
        value=tcl.evaluate(design,text,out/(name+'-evaluation.json'))
        item.update(status='PASS',elapsedSeconds=time.monotonic()-start)
        path.write_text(json.dumps(stages,indent=2)+'\n')
        return value
    def checkpoint(name, expected):
        path=out/(name+'.odb'); design.writeDb(str(path))
        fresh=odb.dbDatabase.create(); odb.read_db(fresh,str(path))
        reopened=fresh.getChip().getBlock()
        if base.snapshot(reopened) != expected: raise ValueError('serialized stage snapshot differs')
        if reservation['plan'] is not None: taps.audit_reservation(reopened,reservation['plan'])
        return ref(path)
    command(insertion_commands(checked(b['library']).read_text(),b['allowedMasters']),'repair-design')
    command('write_sdc '+cts.quote(out/'actual-constraints.sdc'),'constraints-export')
    constraint_readback=constraints_readback((out/'actual-constraints.sdc').read_text())
    (out/'constraints-readback.json').write_text(json.dumps(constraint_readback,indent=2)+'\n')
    after = base.snapshot(block)
    (out/'after.json').write_text(json.dumps(after,indent=2)+'\n')
    # Retain authenticated snapshots even when subsequent structural proof fails.
    for item in (out/'before.json',out/'after.json'):
        with item.open('rb') as stream: os.fsync(stream.fileno())
    flow.write_new(out/'snapshot-seal.json',dict(schemaVersion='acg.repair-snapshots-before-guard.v1',
        request=req_ref,source=ref(__file__),branch=branch,stage=stage,
        sourceCheckpoint=b['placedCheckpoint'],before=ref(out/'before.json'),after=ref(out/'after.json'),
        eligibleForFlow=False,eligibleForPpa=False))
    directory=os.open(out,os.O_RDONLY|os.O_DIRECTORY)
    try: os.fsync(directory)
    finally: os.close(directory)
    preserve_original_pg(before,after)
    capacity=capacity_record(block,before,after)
    (out/'capacity.json').write_text(json.dumps(capacity,indent=2)+'\n')
    topology=audited_policy(before,after,b,capacity) if stage == 'insert' else placement_identity(before,after)
    if reservation['plan'] is not None: taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'after-master-evaluation.json')
    geometry_result = None
    # Serialization happens before optional reporting; insertion is never called legal.
    checkpoint_ref=checkpoint('repair-design' if stage == 'insert' else 'repaired',after)
    # Structural checkpoint only. Fresh CTS restores and verifies case/activity.
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'final-units-evaluation.json')
    result=dict(schemaVersion=SCHEMA,status='COMPLETED_INSERTION_ONLY' if stage == 'insert' else 'SCOPED_STRUCTURAL_REPAIR',
        branch=branch,stage=stage,request=req_ref,policyDigest=req['policyDigest'],
        sourceCheckpoint=prior['checkpoint'] if prior else b['placedCheckpoint'],insertionSeal=insertion,
        checkpoint=checkpoint_ref,before=ref(out/'before.json'),after=ref(out/'after.json'),
        topology=topology,finalGeometry=geometry_result,density=None,capacity=capacity,
        capacityReport=ref(out/'capacity.json'),constraints=constraint_readback,
        constraintExport=ref(out/'actual-constraints.sdc'),constraintReadback=ref(out/'constraints-readback.json'),
        activity=POLICY['activity'],power=POLICY['power'],
        legalPlacement=stage=='place',eligibleForFlow=False,eligibleForPpa=False)
    (out/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_REPAIR_INSERTION_SERIALIZED' if stage == 'insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',flush=True)
    return result


def verify_lease(request,lease_ref,output,affinity):
    lease=read(lease_ref)
    wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-pre-cts-repair-v2',
        plan=request,planSha256=request['sha256'],output=str(Path(output).resolve()),
        **BOUNDS,maxSeconds=BOUNDS['wallSeconds'])
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()):
        raise ValueError('fresh repair owner lease/bounds differ')
    if type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:
        raise ValueError('singleton inherited affinity differs')
    return lease


def validate_stage(req,request,name,work,text,actual):
    expected=dict(schemaVersion=SCHEMA,status='COMPLETED_INSERTION_ONLY',
        request=request,branch=name,stage='insert',policyDigest=req['policyDigest'],
        activity=POLICY['activity'],power=POLICY['power'],legalPlacement=False,
        eligibleForFlow=False,eligibleForPpa=False,insertionSeal=None)
    if any(actual.get(k)!=v for k,v in expected.items()) or text.count('ACG_REPAIR_INSERTION_SERIALIZED')!=1:
        raise ValueError('actual insertion completion/identity/scope differs')
    if (actual['constraints']!=constraints_readback(checked(actual['constraintExport']).read_text())
        or actual['constraints']!=read(actual['constraintReadback'])
        or actual['capacity']!=read(actual['capacityReport'])):
        raise ValueError('actual capacity/constraint readback differs')
    if actual['checkpoint']['path']!=str(work/'repair-design.odb'):
        raise ValueError('native checkpoint ownership differs')
    if actual['sourceCheckpoint']!=req['effective']['branches'][name]['placedCheckpoint']:
        raise ValueError('insertion imported a different source checkpoint')
    before=read(actual['before']); after=read(actual['after'])
    b=req['effective']['branches'][name]
    topology=audited_policy(before,after,b,actual['capacity'])
    preserve_original_pg(before,after)
    if actual['topology']!=topology: raise ValueError('recomputed insertion graph differs')
    for key in ('checkpoint','before','after','capacityReport','constraintExport','constraintReadback'):
        proof.owned(actual[key],work)
    # Capacity is independently derived from native rows; a host verifier can
    # authenticate its file and consistency, never invent native row geometry.
    return actual


def verify_process(req,request,lease,name,output,item):
    work=Path(output)/name
    p=item['process']
    if (p.get('argv')!=stage_argv(req,request,name,'insert',work)
        or type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid']
        or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[]):
        raise ValueError('native identity/exit/cleanup differs')
    if (type(p.get('elapsedSeconds')) not in (int,float) or not math.isfinite(p['elapsedSeconds'])
        or not 0<=p['elapsedSeconds']<=183): raise ValueError('native resource bound differs')
    if proof.live_group_members(p['pgid']): raise ValueError('native group still live')
    if item.get('result')!=ref(work/'result.json') or item.get('nativeLog')!=ref(Path(output)/(name+'.log')):
        raise ValueError('native output/log ownership differs')
    from common_eda_units_v1 import verify as verify_units
    actual=validate_stage(req,request,name,work,checked(item['nativeLog']).read_text(),read(item['result']))
    observed=verify_units(checked(item['nativeLog']).read_text())
    if item.get('commandUnitsReadback')!=observed or item.get('checkpoint')!=actual['checkpoint']:
        raise ValueError('actual units/checkpoint binding differs')
    return actual


def execute(request,lease_ref,output):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    started=time.monotonic(); req=read(request); recheck(req)
    if str(Path(output))!=req['nativeRoot']: raise ValueError('exclusive native root differs')
    verify_lease(request,lease_ref,output,os.sched_getaffinity(0))
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    result=dict(schemaVersion=SCHEMA,status='FAILED',request=request,lease=lease_ref,
        stageInput=req['stageInput'],runId=req['runId'],recipe=req['recipe'],
        commonLockSha256=req['commonLockSha256'],predecessor=req['predecessor'],branches={},
        legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False)
    try:
        for name in proof.BRANCHES:
            recheck(req); checked(request);checked(lease_ref)
            remaining=BOUNDS['wallSeconds']-(time.monotonic()-started)-3
            if remaining<=3: raise TimeoutError('paired repair deadline exhausted')
            work=out/name; log=out/(name+'.log')
            item=dict(status='FAILED',process={});result['branches'][name]=item
            cts.run_native(stage_argv(req,request,name,'insert',work),log,min(180,remaining-3),item['process'])
            actual=validate_stage(req,request,name,work,log.read_text(),read(ref(work/'result.json')))
            item.update(status='COMPLETED_INSERTION_ONLY',result=ref(work/'result.json'),
                checkpoint=actual['checkpoint'],nativeLog=ref(log),commandUnitsReadback=units.verify(log.read_text()))
            verify_process(req,request,read(lease_ref),name,out,item)
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],
                      result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_FRESH_INSERTION_ONLY'
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error)
        raise
    finally:
        try:
            checked(request);checked(lease_ref);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:
            result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-started
        if result['elapsedSeconds']>BOUNDS['wallSeconds']:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[]
        for p in sorted(out.rglob('*')):
            if p.is_file():
                try: result['retainedFiles'].append(ref(p))
                except BaseException as error:
                    result.update(status='FAILED',retentionError=str(error))
        flow.write_new(out/'receipt.json',result)
    if result['status']!='PAIRED_FRESH_INSERTION_ONLY': raise RuntimeError('repair integrity/deadline failed')
    return result


@proof.stage_verifier('repair')
def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);request=receipt['request'];req=read(request);recheck(req)
    if req['stageInput']!=stage_input: raise ValueError('wrong current-run stage input')
    out=Path(req['nativeRoot'])
    if checked(receipt_ref)!=out/'receipt.json':raise ValueError('receipt outside exclusive run stage')
    lease=read(receipt['lease']);verify_lease(request,receipt['lease'],out,{lease['cpu']})
    expected=dict(schemaVersion=SCHEMA,status='PAIRED_FRESH_INSERTION_ONLY',
        stageInput=stage_input,runId=req['runId'],recipe=req['recipe'],
        commonLockSha256=req['commonLockSha256'],predecessor=req['predecessor'],
        legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False,inputsUnchanged=True)
    if any(receipt.get(k)!=v for k,v in expected.items()) or set(receipt.get('branches',{}))!=set(proof.BRANCHES):
        raise ValueError('completed actual paired insertion required')
    elapsed=receipt.get('elapsedSeconds')
    if type(elapsed) not in (int,float) or not math.isfinite(elapsed) or not 0<=elapsed<=600:
        raise ValueError('paired wall bound differs')
    results={}
    for name in proof.BRANCHES:
        item=receipt['branches'][name]
        if item.get('status')!='COMPLETED_INSERTION_ONLY':raise ValueError('branch insertion failed')
        results[name]=verify_process(req,request,lease,name,out,item)
    from common_eda_units_v1 import compare
    compare(receipt['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],
            receipt['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
    for r in receipt['retainedFiles']:proof.owned(r,out)
    recheck(req);checked(request);checked(receipt_ref);checked(receipt['lease'])
    return dict(schemaVersion=SCHEMA,status='AUTHENTICATED_FRESH_INSERTION_PAIR',
        request=request,receipt=receipt_ref,stageInput=stage_input,predecessor=req['predecessor'],
        effective=req['effective'],branches=results,eligibleForFlow=False,eligibleForPpa=False,
        nextStage='fresh floorplan wrapper required; legacy floorplan v4 is unsupported')


if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='check' and not args:recheck(read(r));print('READY_NO_NATIVE')
    elif action=='native' and len(args)==3:native(r,*args)
    elif action=='execute' and len(args)==3:execute(r,dict(path=args[0],sha256=args[1]),args[2])
    else:raise ValueError('invalid fresh repair command')
