"""Placement-only continuation of sealed matched 500 ps V4 insertions.
No insertion, activity or power reporting. Frozen previous runs stay immutable.
"""
import copy, json, os, sys, time
from pathlib import Path
import common_prects_data_repair_v4 as insertion
import common_prects_data_repair_v3 as ancestor
import repair_density_probe_v1 as probe
import tap_reserved_cts_v4 as placement
from physical_bringup_placement import placement_density
base=insertion.base
ref,checked,digest=insertion.ref,insertion.checked,insertion.digest
placement_identity=insertion.placement_identity
preserve_original_pg=insertion.preserve_original_pg
SCHEMA='acg.common-prects-data-repair.v5'
BOUNDS=dict(nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True)
POLICY=dict(insertion.POLICY,schemaVersion=SCHEMA,stageOrder=['reference-place','treatment-place'],
    recovery='both exact completed V4 insertions; no reinsertion',
    scope='full warm GPL then DPL, structural diagnostic only; fresh CTS and electrical domain required',
    capacity='existing estimator/margin guard; no new density or geometry policy')

def closure():return probe.closure()+[ref(probe.__file__),ref(__file__)]

def density_evidence(request_ref,receipt_ref):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    request=json.loads(checked(request_ref).read_text());receipt=json.loads(checked(receipt_ref).read_text())
    if receipt.get('status')!='PAIRED_READONLY_DENSITY_OBSERVATION' or receipt.get('request')!=request_ref or receipt.get('inputsUnchanged') is not True:
        raise ValueError('completed unchanged density observation required')
    lease=receipt['lease'];allocation=json.loads(checked(lease).read_text())
    probe.verify_lease(request_ref,lease,Path(receipt_ref['path']).parent,{allocation['cpu']})
    for branch in ('reference','treatment'):
        item=receipt['branches'][branch];actual=json.loads(checked(item['result']).read_text());work=Path(item['result']['path']).parent
        process=item['process'];text=checked(item['nativeLog']).read_text()
        if (process.get('exitCode')!=0 or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]
            or process.get('argv')!=probe.argv(request,request_ref,branch,work)
            or not 0<process.get('elapsedSeconds',0)<=63 or item.get('observation')!=actual
            or actual.get('request')!=request_ref or actual.get('branch')!=branch or actual.get('snapshotUnchanged') is not True
            or actual.get('checkpoint')!=request['branches'][branch]['checkpoint']
            or text.count('ACG_REPAIR_DENSITY_READONLY_COMPLETE')!=1 or units.verify(text)!=item['units']):
            raise ValueError('density actual process/readback identity differs')
        expected=probe.assessment(actual['uniformLowerBound'],request['branches'][branch]['capacity'])
        if any(actual.get(k)!=v for k,v in expected.items()) or expected['status']!='ESTIMATOR_ACCEPTS_MARGIN_NOT_PLACEMENT':
            raise ValueError('existing density margin guard unavailable')
    return receipt

def prepare(insertion_request,insertion_receipt,density_request,density_receipt,output):
    prior=json.loads(checked(insertion_request).read_text())
    req=dict(schemaVersion=SCHEMA,status='PREPARED_SCOPED_STRUCTURAL_REPAIR',
        insertionRequest=insertion_request,insertionReceipt=insertion_receipt,densityRequest=density_request,
        densityReceipt=density_receipt,effectiveRequest=prior['effectiveRequest'],openroad=prior['openroad'],
        policy=POLICY,policyDigest=digest(POLICY),bounds=BOUNDS,source=ref(__file__),sources=closure(),eligibleForFlow=False,eligibleForPpa=False)
    recheck(req);path=Path(output);path.parent.mkdir(parents=True,exist_ok=False)
    path.write_text(json.dumps(req,indent=2)+'\n');return ref(path)

def recheck(req,deep=True):
    from measured_characterization_v1 import references
    if (req.get('schemaVersion')!=SCHEMA or req.get('status')!='PREPARED_SCOPED_STRUCTURAL_REPAIR'
        or req.get('source')!=ref(__file__) or req.get('sources')!=closure() or req.get('policy')!=POLICY
        or req.get('policyDigest')!=digest(POLICY) or req.get('bounds')!=BOUNDS
        or req.get('eligibleForFlow') is not False or req.get('eligibleForPpa') is not False):raise ValueError('placement policy/source/bounds differ')
    for item in references(req):checked(item)
    p=json.loads(checked(req['densityRequest']).read_text())
    if p['insertionRequest']!=req['insertionRequest'] or p['insertionReceipt']!=req['insertionReceipt']:
        raise ValueError('density uses different insertion lineage')
    effective=probe.validate_inputs(p,deep=deep);density_evidence(req['densityRequest'],req['densityReceipt'])
    if req['effectiveRequest']!=json.loads(checked(req['insertionRequest']).read_text())['effectiveRequest'] or req['openroad']!=p['openroad']:
        raise ValueError('effective geometry/model/runtime differs')
    return effective

def insertion_input(req_ref,branch,seal_ref):
    req=json.loads(checked(req_ref).read_text());receipt=json.loads(checked(req['insertionReceipt']).read_text())
    if branch not in ('reference','treatment') or seal_ref!=receipt['branches'][branch]['seal']:
        raise ValueError('exact branch V4 insertion seal required')
    return insertion.verify_insertion(req['insertionRequest'],branch,seal_ref)

def stage_argv(req,r,branch,stage,work,seal):
    return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],'native',r['path'],r['sha256'],branch,stage,str(work),seal['path'],seal['sha256']]

def native(req_ref, branch, stage, output, insertion=None):
    from openroad import Tech, Design
    import odb
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    from physical_bringup_placement import geometry, audit_geometry
    req = json.loads(checked(req_ref).read_text()); original = recheck(req,deep=False)
    if branch not in ('reference','treatment') or stage != 'place':
        raise ValueError('unknown branch/stage')
    b = original['branches'][branch]
    prior = insertion_input(req_ref,branch,insertion)
    out = Path(output); out.mkdir(exist_ok=False)
    technology = Tech(); design = Design(technology)
    design.readDb(str(checked(prior['checkpoint'])))
    for item in b['additionalLefs']: technology.readLef(str(checked(item)))
    buffer = b['roles']['cts_buffer'][0]
    load = 'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library']))+'\n'
    load += 'set acg_buf [get_lib_cells '+cts.quote(buffer)+']\n'
    load += 'if {[llength $acg_buf]!=1 || ![get_property [lindex $acg_buf 0] is_buffer] || [get_property [lindex $acg_buf 0] dont_use]} {error "selected repair buffer unavailable"}\n'
    tcl.evaluate(design,load,out/'load-evaluation.json')
    tcl.evaluate(design,base.render_restore(original,branch),out/'restore-evaluation.json')
    block = design.getBlock()
    reservation = json.loads(checked(b['reservation']).read_text())
    spec = copy.deepcopy(b['masterSpec'])
    if reservation['plan'] is not None:
        m = reservation['actualTapMaster']
        spec[m['name']] = dict(sizeUm=[m['width']/reservation['dbu'],m['height']/reservation['dbu']],pins=sorted(m['pg']))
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
    command('set_max_transition 0.5 [current_design]\nset_max_capacitance 0.04 [current_design]\nset_max_fanout 20 [current_design]','retained-constraints')
    # Unlike -incremental, full GPL does not return early for all-PLACED cells.
    seed = placement.warmstart_inventory(block)
    (out/'placement-seed.json').write_text(json.dumps(seed,indent=2)+'\n')
    rows, instances, core = geometry(block)
    row_area=sum((r['bbox'][2]-r['bbox'][0])*(r['bbox'][3]-r['bbox'][1]) for r in rows)
    inst_area=sum((i['bbox'][2]-i['bbox'][0])*(i['bbox'][3]-i['bbox'][1]) for i in instances)
    lower=float(command('gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0','density'))
    density=placement_density(lower,inst_area/row_area)
    density_record=dict(uniformLowerBound=lower,instanceAreaDbu2=inst_area,rowAreaDbu2=row_area,
        occupation=inst_area/row_area,density=density,branchDerived=True)
    (out/'density.json').write_text(json.dumps(density_record,indent=2)+'\n')
    commands=placement.placement_commands(density)
    command(commands[0],'global-placement')
    global_state=base.snapshot(block); placement_identity(before,global_state)
    global_checkpoint=checkpoint('global-placed',global_state)
    (out/'global-checkpoint.json').write_text(json.dumps(dict(status='UNLEGALIZED_GLOBAL_PLACEMENT_ONLY',
        checkpoint=global_checkpoint,request=req_ref,branch=branch,eligibleForPpa=False),indent=2)+'\n')
    for index,text in enumerate(commands[1:]): command(text,'legalize-'+str(index))
    command('estimate_parasitics -placement','estimate')
    after = base.snapshot(block)
    (out/'after.json').write_text(json.dumps(after,indent=2)+'\n')
    preserve_original_pg(before,after)
    topology=placement_identity(before,after)
    if reservation['plan'] is not None: taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'after-master-evaluation.json')
    if geometry(block)[0] != rows or geometry(block)[2] != core: raise ValueError('placement changed rows/core')
    geometry_result = audit_geometry(*geometry(block))
    # Serialization happens before optional reporting; insertion is never called legal.
    checkpoint_ref=checkpoint('repaired',after)
    # Structural checkpoint only. Fresh CTS restores and verifies case/activity.
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'final-units-evaluation.json')
    result=dict(schemaVersion=SCHEMA,status='SCOPED_STRUCTURAL_REPAIR',
        branch=branch,stage=stage,request=req_ref,policyDigest=req['policyDigest'],
        sourceCheckpoint=prior['checkpoint'],insertionSeal=insertion,
        checkpoint=checkpoint_ref,before=ref(out/'before.json'),after=ref(out/'after.json'),
        topology=topology,finalGeometry=geometry_result,density=density_record,globalCheckpoint=global_checkpoint,
        globalCheckpointRecord=ref(out/'global-checkpoint.json'),
        activity=POLICY['activity'],power=POLICY['power'],
        legalPlacement=True,eligibleForFlow=False,eligibleForPpa=False)
    if stage == 'place':
        design.writeDef(str(out/'repaired.def'))
        command('write_verilog '+cts.quote(out/'repaired.v'),'verilog')
        result.update(physicalDef=ref(out/'repaired.def'),mappedVerilog=ref(out/'repaired.v'),
            electricalObservation='UNAVAILABLE_UNTIL_FRESH_CTS_CASE_ACTIVITY_RESTORE')
    (out/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',flush=True)
    return result


def verify_lease(r,l,out,affinity):
    lease=json.loads(checked(l).read_text());wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-placement-v5',plan=r,planSha256=r['sha256'],output=str(Path(out).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,wallSeconds=2100,maxSeconds=2100,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()) or type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:
        raise ValueError('exact placement lease/bounds/affinity differ')
    return lease

def validate_stage(req,r,branch,work,text,actual):
    if (actual.get('schemaVersion')!=SCHEMA or actual.get('status')!='SCOPED_STRUCTURAL_REPAIR'
        or actual.get('request')!=r or actual.get('branch')!=branch or actual.get('stage')!='place'
        or actual.get('policyDigest')!=req['policyDigest'] or text.count('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED')!=1
        or actual.get('legalPlacement') is not True or actual.get('eligibleForFlow') is not False or actual.get('eligibleForPpa') is not False
        or actual.get('activity')!=POLICY['activity'] or actual.get('power')!=POLICY['power']):raise ValueError('placement completion/scope differs')
    prior=insertion_input(r,branch,actual['insertionSeal'])
    if actual.get('sourceCheckpoint')!=prior['checkpoint']:raise ValueError('placement source checkpoint differs')
    for k in ('checkpoint','before','after','globalCheckpoint','globalCheckpointRecord','mappedVerilog','physicalDef'):checked(actual[k])
    if actual['checkpoint']['path']!=str(work/'repaired.odb') or actual['globalCheckpoint']['path']!=str(work/'global-placed.odb'):
        raise ValueError('placement checkpoint path differs')
    before=json.loads(checked(actual['before']).read_text());after=json.loads(checked(actual['after']).read_text())
    if before!=json.loads(checked(prior['after']).read_text()) or placement_identity(before,after)!=actual['topology']:
        raise ValueError('placement topology/fixed/PG identity differs')
    global_record=json.loads(checked(actual['globalCheckpointRecord']).read_text())
    if global_record!={'status':'UNLEGALIZED_GLOBAL_PLACEMENT_ONLY','checkpoint':actual['globalCheckpoint'],'request':r,'branch':branch,'eligibleForPpa':False}:
        raise ValueError('saved GPL checkpoint binding differs')
    return actual

def execute(r,l,out):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    start=time.monotonic();req=json.loads(checked(r).read_text());recheck(req);verify_lease(r,l,out,os.sched_getaffinity(0))
    work=Path(out);work.mkdir(exist_ok=False);result=dict(schemaVersion=SCHEMA,status='FAILED',request=r,lease=l,branches={},preflightSeconds=time.monotonic()-start,activity=POLICY['activity'],power=POLICY['power'],eligibleForFlow=False,eligibleForPpa=False)
    try:
        prior=json.loads(checked(req['insertionReceipt']).read_text())
        for branch in ('reference','treatment'):
            native_work=work/(branch+'-place');log=work/(branch+'-place.log');seal=prior['branches'][branch]['seal'];item={'status':'FAILED','process':{}};result['branches'][branch]=item
            remaining=2097-(time.monotonic()-start)
            if remaining<=3:raise TimeoutError('outer deadline exhausted before placement')
            cts.run_native(stage_argv(req,r,branch,'place',native_work,seal),log,min(900,remaining-3),item['process'])
            actual=json.loads((native_work/'result.json').read_text());text=log.read_text();validate_stage(req,r,branch,native_work,text,actual)
            item.update(status='SCOPED_STRUCTURAL_REPAIR',request=r,branch=branch,stage='place',result=ref(native_work/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log),commandUnitsReadback=units.verify(text))
            seal_path=work/(branch+'-place-receipt.json');seal_path.write_text(json.dumps(item,indent=2)+'\n');item['seal']=ref(seal_path)
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_SCOPED_STRUCTURAL_REPAIR_V4_INSERTIONS'
    except BaseException as error:result['error']=type(error).__name__+': '+str(error);raise
    finally:
        post=time.monotonic()
        try:checked(r);checked(l);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['postflightSeconds']=time.monotonic()-post;result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>2100:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[ref(p) for p in sorted(work.rglob('*')) if p.is_file()]
        (work/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status']!='PAIRED_SCOPED_STRUCTURAL_REPAIR_V4_INSERTIONS':raise RuntimeError('placement integrity/deadline failed')
    return result

if __name__=='__main__':
    action,path,sha,*rest=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='native' and len(rest)==5:native(r,rest[0],rest[1],rest[2],dict(path=rest[3],sha256=rest[4]))
    elif action=='execute' and len(rest)==3:execute(r,dict(path=rest[0],sha256=rest[1]),rest[2])
    else:raise ValueError('invalid action/arguments')
