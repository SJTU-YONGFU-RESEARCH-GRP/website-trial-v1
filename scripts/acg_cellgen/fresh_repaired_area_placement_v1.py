"""Fresh current-run repaired-area placement; no historical floorplan authority.

Uses validated placement V2 native GPL/DPL/serialization kernels and the fresh
floorplan verifier. The selected master inventory comes from authenticated fresh
mapping/placement ancestry, never a historical official basis. Native unrun.
"""
import copy,json,math,os,time
from pathlib import Path
import fresh_repaired_area_floorplan_v1 as floor
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import repaired_area_placement_v2 as installed
from physical_bringup_placement import placement_density
ref,checked,digest=proof.reference,proof.checked,proof.digest
read=proof.read
base=installed.base
placement=installed.placement
placement_identity=installed.placement_identity
preserve_original_pg=installed.preserve_original_pg
SCHEMA='acg.fresh-repaired-area-placement.v1'
BOUNDS=dict(nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True)
POLICY=dict(installed.POLICY,schemaVersion=SCHEMA,
    recovery='verified current-run fresh floorplan only; no historical checkpoints',
    masterInventory='authenticated fresh selected-library mapped masters and derived support')


def closure():
    import ast
    pending=[Path(__file__).resolve()];seen=set();root=Path(__file__).parent
    while pending:
        p=pending.pop().resolve()
        if p in seen:continue
        seen.add(p)
        for n in ast.walk(ast.parse(p.read_text())):
            names=([a.name.split('.')[0] for a in n.names] if isinstance(n,ast.Import)
                else [n.module.split('.')[0]] if isinstance(n,ast.ImportFrom) and n.module else [])
            for name in names:
                q=root/(name+'.py')
                if q.is_file() and q.resolve() not in seen:pending.append(q)
    return [ref(p) for p in sorted(seen)]


def context(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    prior=flow.predecessor(intent['run'],'placement')
    if intent!=flow.identity(intent['run'],'placement',prior) or checked(stage_input)!=flow.stage_path(root,'placement')/'stage-input.json':
        raise ValueError('fresh placement current-run identity/path differs')
    if prior is None:raise ValueError('fresh floorplan predecessor required')
    return intent,run,recipe,root


def floor_evidence(intent):
    prior=flow.verify_stage(intent['run'],'floorplan')
    if prior!=read(intent['predecessor']):raise ValueError('fresh floorplan predecessor differs')
    req=read(prior['producerRequest'])
    return floor.verify(req['stageInput'],prior['producerReceipt'])


@proof.stage_verifier('placement')
def derived(stage_input):
    intent,run,recipe,root=context(stage_input);pair=floor_evidence(intent)
    if pair.get('status')!='AUTHENTICATED_FRESH_FLOORPLAN_PAIR' or pair.get('stageInput',{}).get('path')!=str(flow.stage_path(root,'floorplan')/'stage-input.json'):
        raise ValueError('actual current-run paired floorplan required')
    effective=pair['effective'];floor.insertion.validate_effective(effective,recipe,root)
    receipt=read(pair['receipt']);branches={}
    for b in proof.BRANCHES:
        actual=pair['branches'][b]
        for k in ('checkpoint','reservation','after'):
            proof.owned(actual[k],flow.stage_path(root,'floorplan')/'native'/b)
        item=receipt['branches'][b]
        if item['checkpoint']!=actual['checkpoint'] or read(item['result'])!=actual:
            raise ValueError('verified floorplan result binding differs')
        proof.owned(item['result'],flow.stage_path(root,'floorplan')/'native'/b)
        branches[b]=dict(checkpoint=actual['checkpoint'],reservation=actual['reservation'],floorplanResult=item['result'])
    return dict(schemaVersion=SCHEMA,status='PREPARED_FRESH_STRUCTURAL_PLACEMENT',stageInput=stage_input,
        run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],
        predecessor=intent['predecessor'],floorplanRequest=pair['request'],floorplanReceipt=pair['receipt'],
        effective=effective,branches=branches,openroad=effective['openroad'],
        policy=POLICY,policyDigest=digest(POLICY),bounds=BOUNDS,source=ref(__file__),sources=closure(),
        nativeRoot=str(flow.stage_path(root,'placement')/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    req=derived(stage_input)
    if Path(output)!=Path(req['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive request path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,req)
    return ref(output)


def direct_refs(value):
    # Hash each directly sealed artifact once; never open its ancestors' JSON here.
    seen=set()
    def visit(item):
        if isinstance(item,dict):
            if set(item)=={'path','sha256'}:
                key=(item['path'],item['sha256'])
                if key not in seen:checked(item);seen.add(key)
            else:
                for child in item.values():visit(child)
        elif isinstance(item,list):
            for child in item:visit(child)
    visit(value)
    return len(seen)


@proof.stage_verifier('placement')
def recheck(req,deep=True):
    if deep:
        if req!=derived(req['stageInput']):raise ValueError('fresh placement sources/policy/predecessor differ')
    else:
        # Only controller pre/post checks walk the full current-run ancestry.
        # Native receives the hash-pinned request argv and rechecks all direct
        # artifacts, helper bytes and branch geometry; no persistent cache.
        if (req.get('schemaVersion')!=SCHEMA or req.get('policy')!=POLICY
            or req.get('policyDigest')!=digest(POLICY) or req.get('bounds')!=BOUNDS
            or req.get('source')!=ref(__file__) or req.get('sources')!=closure()):
            raise ValueError('sealed placement kernel/policy differs')
        direct_refs(req)
        intent=read(req['stageInput'])
        for key in ('run','runId','recipe','commonLockSha256','predecessor'):
            if intent.get(key)!=req.get(key):raise ValueError('sealed placement identity differs')
        if intent.get('stage')!='placement' or req['nativeRoot']!=str(Path(req['stageInput']['path']).parent/'native'):
            raise ValueError('sealed placement stage/path differs')
    floors={b:read(req['branches'][b]['floorplanResult']) for b in proof.BRANCHES}
    if not deep:
        for b,actual in floors.items():
            if actual['checkpoint']!=req['branches'][b]['checkpoint'] or actual['reservation']!=req['branches'][b]['reservation']:
                raise ValueError('sealed floorplan output differs')
            direct_refs(actual)
    return req['effective'],floors

def tap_inventory_spec(reservation,master,dbu,expected_name):
    plan=reservation.get('plan')
    if not isinstance(plan,dict) or not isinstance(dbu,int) or dbu<=0 or master.get('name')!=expected_name:
        raise ValueError('authenticated tap master and native DBU required')
    items=plan.get('insertions')
    if not isinstance(items,list) or not items:raise ValueError('external tap insertion ledger required')
    for item in items:
        box=item.get('bbox',[])
        if (item.get('master')!=expected_name or item.get('pg')!=master.get('pg') or len(box)!=4
            or box[2]-box[0]!=master.get('width') or box[3]-box[1]!=master.get('height')):
            raise ValueError('tap insertion differs from authenticated native master')
    return dict(sizeUm=[master['width']/dbu,master['height']/dbu],pins=sorted(master['pg']))

def stage_argv(req,r,branch,work):
    return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],
        'native',r['path'],r['sha256'],branch,'place',str(work)]

def native(req_ref, branch, stage, output):
    from openroad import Tech, Design
    import odb
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    from physical_bringup_placement import geometry, audit_geometry
    req = json.loads(checked(req_ref).read_text()); original, floors = recheck(req,deep=False)
    if branch not in ('reference','treatment') or stage != 'place':
        raise ValueError('unknown branch/stage')
    b = original['branches'][branch]
    prior = floors[branch]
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
    reservation = json.loads(checked(prior['reservation']).read_text())
    spec = copy.deepcopy(b['masterSpec'])
    if reservation['plan'] is not None:
        floor_request=read(req['floorplanRequest'])
        tap_name=floor_request['branches'][branch]['tapMaster']
        master=taps.native_master(block.getDb(),tap_name)
        spec[tap_name]=tap_inventory_spec(reservation,master,block.getDb().getTech().getDbUnitsPerMicron(),tap_name)
        taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'before-master-evaluation.json')
    before = base.snapshot(block)
    if prior and before != json.loads(checked(prior['after']).read_text()):
        raise ValueError('fresh floorplan checkpoint differs from retained snapshot')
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
        if floor.canonical(physical_grid(reopened,fresh.getTech()))!=floor.canonical(expected_grid): raise ValueError('serialized physical grid differs')
        if geometry(reopened)[0]!=rows or geometry(reopened)[2]!=core: raise ValueError('serialized rows/core differ')
        return ref(path)
    command('set_max_transition 0.5 [current_design]\nset_max_capacitance 0.04 [current_design]\nset_max_fanout 20 [current_design]','retained-constraints')
    # Unlike -incremental, full GPL does not return early for all-PLACED cells.
    seed = placement.warmstart_inventory(block)
    (out/'placement-seed.json').write_text(json.dumps(seed,indent=2)+'\n')
    rows, instances, core = geometry(block)
    physical_grid=floor.physical.physical_grid
    floorcanonical=floor.canonical
    report=json.loads(checked(prior['floorplan']).read_text())
    expected_grid={k:v for k,v in report['physicalGrid'].items() if k!='tracks'}
    if floorcanonical(physical_grid(block,block.getDb().getTech()))!=floorcanonical(expected_grid): raise ValueError('floorplan physical grid differs')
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
    if floorcanonical(physical_grid(block,block.getDb().getTech()))!=floorcanonical(expected_grid): raise ValueError('placement changed tracks or IO')
    geometry_result = audit_geometry(*geometry(block))
    # Serialization happens before optional reporting; floorplan is never called legal.
    checkpoint_ref=checkpoint('repaired',after)
    # Structural checkpoint only. Fresh CTS restores and verifies case/activity.
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'final-units-evaluation.json')
    result=dict(schemaVersion=SCHEMA,status='SCOPED_STRUCTURAL_REPAIR',
        branch=branch,stage=stage,request=req_ref,policyDigest=req['policyDigest'],
        sourceCheckpoint=prior['checkpoint'],floorplanReceipt=req['floorplanReceipt'], floorplanResult=req['branches'][branch]['floorplanResult'], reservation=prior['reservation'],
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


def validate_stage(req,r,branch,work,text,actual):
    floors=recheck(req,deep=False)[1]; prior=floors[branch]
    if (actual.get('schemaVersion')!=SCHEMA or actual.get('status')!='SCOPED_STRUCTURAL_REPAIR' or actual.get('request')!=r
        or actual.get('branch')!=branch or actual.get('stage')!='place' or actual.get('policyDigest')!=req['policyDigest']
        or actual.get('sourceCheckpoint')!=prior['checkpoint'] or actual.get('floorplanReceipt')!=req['floorplanReceipt']
        or actual.get('floorplanResult')!=req['branches'][branch]['floorplanResult'] or actual.get('reservation')!=prior['reservation']
        or actual.get('legalPlacement') is not True or actual.get('eligibleForFlow') is not False or actual.get('eligibleForPpa') is not False
        or actual.get('activity')!=POLICY['activity'] or actual.get('power')!=POLICY['power']
        or text.count('ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED')!=1):raise ValueError('placement completion/source/scope differs')
    for k in ('checkpoint','before','after','globalCheckpoint','globalCheckpointRecord','mappedVerilog','physicalDef'):proof.owned(actual[k],work)
    if actual['checkpoint']['path']!=str(work/'repaired.odb') or actual['globalCheckpoint']['path']!=str(work/'global-placed.odb'):raise ValueError('placement output paths differ')
    before=read(actual['before']);after=read(actual['after'])
    if before!=read(prior['after']) or placement_identity(before,after)!=actual['topology']:raise ValueError('floorplan snapshot/topology differs')
    preserve_original_pg(before,after)
    gr=read(actual['globalCheckpointRecord'])
    if gr!={'status':'UNLEGALIZED_GLOBAL_PLACEMENT_ONLY','checkpoint':actual['globalCheckpoint'],'request':r,'branch':branch,'eligibleForPpa':False}:raise ValueError('global checkpoint differs')
    return actual

def verify_lease(r,l,out,affinity):
    lease=read(l);wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-repaired-area-placement-v1',plan=r,planSha256=r['sha256'],output=str(Path(out).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=3,wallSeconds=2100,maxSeconds=2100,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()) or type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:raise ValueError('placement lease differs')
    return lease

def execute(r,l,out):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    start=time.monotonic();req=read(r);recheck(req)
    if str(Path(out))!=req['nativeRoot']:raise ValueError('exclusive native output root differs')
    verify_lease(r,l,out,os.sched_getaffinity(0))
    work=Path(out);work.mkdir(exist_ok=False);result=dict(schemaVersion=SCHEMA,status='FAILED',request=r,lease=l,stageInput=req['stageInput'],runId=req['runId'],recipe=req['recipe'],commonLockSha256=req['commonLockSha256'],predecessor=req['predecessor'],branches={},activity=POLICY['activity'],power=POLICY['power'],eligibleForFlow=False,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
            checked(r);checked(l);recheck(req,deep=False)
            folder=work/(branch+'-place');log=work/(branch+'-place.log');p={};result['branches'][branch]=dict(status='FAILED',process=p)
            remaining=2097-(time.monotonic()-start)
            if remaining<=3:raise TimeoutError('outer deadline exhausted')
            cts.run_native(stage_argv(req,r,branch,folder),log,min(900,remaining-3),p)
            actual=read(ref(folder/'result.json'));text=log.read_text();validate_stage(req,r,branch,folder,text,actual)
            item=dict(status='SCOPED_STRUCTURAL_REPAIR',request=r,branch=branch,stage='place',process=p,result=ref(folder/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log),commandUnitsReadback=units.verify(text))
            seal=work/(branch+'-place-receipt.json');seal.write_text(json.dumps(item,indent=2)+'\n');item['seal']=ref(seal);result['branches'][branch]=item
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_REFLOORPLANNED_STRUCTURAL_PLACEMENT'
    except BaseException as e:result['error']=type(e).__name__+': '+str(e);raise
    finally:
        try:checked(r);checked(l);recheck(req);result['inputsUnchanged']=True
        except BaseException as e:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(e))
        result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>2100:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[]
        for p in sorted(work.rglob('*')):
            if p.is_file():
                try:result['retainedFiles'].append(ref(p))
                except BaseException as error:result.update(status='FAILED',retentionError=str(error))
        flow.write_new(work/'receipt.json',result)
    if result['status']!='PAIRED_REFLOORPLANNED_STRUCTURAL_PLACEMENT':raise RuntimeError('placement integrity/deadline failed')
    return result

@proof.stage_verifier('placement')
def verify(stage_input,receipt_ref):
    import common_eda_units_v1 as units
    receipt=read(receipt_ref);request_ref=receipt['request'];req=read(request_ref);effective,floors=recheck(req)
    if req['stageInput']!=stage_input or checked(receipt_ref)!=Path(req['nativeRoot'])/'receipt.json':raise ValueError('current-run receipt ownership differs')
    for k in ('stageInput','runId','recipe','commonLockSha256','predecessor'):
        if receipt.get(k)!=req[k]:raise ValueError('paired placement current-run identity differs')
    if (receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='PAIRED_REFLOORPLANNED_STRUCTURAL_PLACEMENT'
        or receipt.get('request')!=request_ref or receipt.get('inputsUnchanged') is not True
        or receipt.get('activity')!=POLICY['activity'] or receipt.get('power')!=POLICY['power']
        or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False
        or type(receipt.get('elapsedSeconds')) not in (int,float) or not math.isfinite(receipt['elapsedSeconds'])
        or not 0<=receipt['elapsedSeconds']<=BOUNDS['wallSeconds'] or set(receipt.get('branches',{}))!={'reference','treatment'}):
        raise ValueError('completed paired regenerated placement required')
    lease=read(receipt['lease']);verify_lease(request_ref,receipt['lease'],Path(receipt_ref['path']).parent,{lease['cpu']})
    for r in receipt['retainedFiles']:proof.owned(r,Path(req['nativeRoot']))
    out={};rc=[]
    for branch in ('reference','treatment'):
        item=receipt['branches'][branch];process=item['process'];work=Path(req['nativeRoot'])/(branch+'-place')
        if item['result']!=ref(work/'result.json') or item['nativeLog']!=ref(Path(req['nativeRoot'])/(branch+'-place.log')):raise ValueError('native output/log ownership differs')
        proof.owned(item['seal'],Path(req['nativeRoot']))
        if type(process.get('pid')) is not int or process['pid']<=0 or process.get('pgid')!=process['pid'] or proof.live_group_members(process['pgid']):raise ValueError('actual native process identity/group differs')
        if (item.get('status')!='SCOPED_STRUCTURAL_REPAIR' or item.get('request')!=request_ref or item.get('branch')!=branch or item.get('stage')!='place'
            or read(item['seal'])!={k:v for k,v in item.items() if k!='seal'}
            or process.get('argv')!=stage_argv(req,request_ref,branch,work) or process.get('exitCode')!=0
            or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]
            or type(process.get('elapsedSeconds')) not in (int,float) or not math.isfinite(process['elapsedSeconds'])
            or not 0<=process['elapsedSeconds']<=903):raise ValueError('placement process/branch/seal differs')
        actual=read(item['result']);text=checked(item['nativeLog']).read_text()
        if validate_stage(req,request_ref,branch,work,text,actual)!=actual or item.get('checkpoint')!=actual['checkpoint']:
            raise ValueError('placement output differs')
        if floor.canonical(units.verify(text))!=floor.canonical(item['commandUnitsReadback']):raise ValueError('placement unit readback differs')
        out[branch]=actual;rc.append(item['commandUnitsReadback']['finalWireRcSi'])
    units.compare(*rc)
    checked(request_ref);checked(receipt_ref);checked(receipt['lease']);recheck(req)
    return dict(schemaVersion=SCHEMA,status='AUTHENTICATED_FRESH_STRUCTURAL_PLACEMENT_PAIR',request=request_ref,receipt=receipt_ref,stageInput=stage_input,effective=effective,branches=out,eligibleForFlow=False,eligibleForPpa=False,nextStage='fresh CTS adapter required; legacy CTS unsupported')

if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='check' and not args:recheck(read(r));print('READY_NO_NATIVE')
    elif action=='native' and len(args)==3:native(r,*args)
    elif action=='execute' and len(args)==3:execute(r,dict(path=args[0],sha256=args[1]),args[2])
    else:raise ValueError('invalid fresh placement command')
