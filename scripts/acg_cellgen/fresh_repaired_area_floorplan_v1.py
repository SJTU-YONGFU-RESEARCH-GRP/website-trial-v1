"""Current-run repaired-area floorplan adapter; no historical repair authority.

Reuses source-bound floorplan V4/helper V3 geometry and serialization kernels.
Both fresh repair branches must verify before preparation. Output is unplaced;
a fresh placement-lineage wrapper is still required before CTS. No admission.
"""
import ast,json,time,os,math
from pathlib import Path
import fresh_pre_cts_repair_v1 as insertion
import paired_staged_flow_v1 as flow
import paired_stage_provenance_v1 as proof
import repaired_area_floorplan_v3 as physical
import repaired_area_floorplan_stage_v4 as installed
from physical_bringup_placement import geometry
ref,checked,digest=proof.reference,proof.checked,proof.digest
SCHEMA='acg.fresh-repaired-area-floorplan.v1'
BOUNDS=dict(nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=300,threads=1,noRetry=True)
MARKER='ACG_REPAIRED_AREA_FLOORPLAN_SERIALIZED'
canonical=lambda x:json.loads(json.dumps(x,allow_nan=False))
read=proof.read


def closure():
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
    prior=flow.predecessor(intent['run'],'floorplan')
    if intent!=flow.identity(intent['run'],'floorplan',prior) or checked(stage_input)!=flow.stage_path(root,'floorplan')/'stage-input.json':
        raise ValueError('current-run floorplan identity/path differs')
    if prior is None:raise ValueError('fresh repair predecessor required')
    return intent,run,recipe,root


def repair_evidence(intent):
    prior=flow.verify_stage(intent['run'],'repair')
    if prior!=read(intent['predecessor']):raise ValueError('repair predecessor differs')
    request=read(prior['producerRequest'])
    return insertion.verify(request['stageInput'],prior['producerReceipt'])


@proof.stage_verifier('floorplan')
def derived(stage_input):
    intent,run,recipe,root=context(stage_input)
    pair=repair_evidence(intent)
    if pair.get('status')!='AUTHENTICATED_FRESH_INSERTION_PAIR' or pair.get('stageInput',{}).get('path')!=str(flow.stage_path(root,'repair')/'stage-input.json'):
        raise ValueError('fresh repaired pair required')
    effective=pair['effective'];insertion.validate_effective(effective,recipe,root)
    support=proof.physical_support(recipe['common'])
    fixture=installed.verify_fixture(recipe['common']['floorplanFixture'],effective['openroad'])
    if read(fixture['plan'])['tracks']!=recipe['common']['tracks']:
        raise ValueError('common tracks differ from authenticated installed fixture')
    branches={}
    for b in proof.BRANCHES:
        actual=pair['branches'][b];reservation=effective['branches'][b]['reservation']
        proof.owned(actual['checkpoint'],flow.stage_path(root,'repair')/'native'/b)
        proof.owned(actual['after'],flow.stage_path(root,'repair')/'native'/b)
        r=read(reservation)
        tap='' if r['plan'] is None else r['actualTapMaster']['name']
        branches[b]=dict(checkpoint=actual['checkpoint'],after=actual['after'],reservation=reservation,
            tapMaster=tap,repairReceipt=pair['receipt'])
    return dict(schemaVersion=SCHEMA,status='PREPARED_FRESH_FLOORPLAN_ONLY',stageInput=stage_input,
        run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],
        predecessor=intent['predecessor'],repairRequest=pair['request'],repairReceipt=pair['receipt'],
        effective=effective,branches=branches,contactCatalog=support['contactCatalog'],
        tracks=recipe['common']['tracks'],installedFixture=recipe['common']['floorplanFixture'],
        openroad=effective['openroad'],source=ref(__file__),sources=closure(),
        policy=physical.POLICY,policyDigest=digest(physical.POLICY),bounds=BOUNDS,
        nativeRoot=str(flow.stage_path(root,'floorplan')/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    req=derived(stage_input)
    if Path(output)!=Path(req['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive request path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,req)
    return ref(output)


@proof.stage_verifier('floorplan')
def recheck(req,deep=True):
    if req!=derived(req['stageInput']):raise ValueError('fresh floorplan source/policy/predecessor differs')
    return req['effective']

def argv(req,req_ref,branch,work):
    return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],'native',req_ref['path'],req_ref['sha256'],branch,str(work)]

def native(req_ref,branch,output):
    from openroad import Tech,Design
    import odb
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    req=json.loads(checked(req_ref).read_text());effective=recheck(req,deep=False)
    if branch not in ('reference','treatment'):raise ValueError('branch differs')
    b=req['branches'][branch];original=effective['branches'][branch]
    work=Path(output);work.mkdir(exist_ok=False)
    tech=Tech();design=Design(tech);design.readDb(str(checked(b['checkpoint'])))
    for r in original['additionalLefs']:tech.readLef(str(checked(r)))
    tech.readLiberty(str(checked(original['library'])))
    tcl.evaluate(design,'set_thread_count 1\n'+units.normalize_tcl('ACG_FLOORPLAN_UNITS'),work/'units-evaluation.json')
    block=design.getBlock();db=block.getDb();before=insertion.base.snapshot(block)
    if before!=json.loads(checked(b['after']).read_text()):raise ValueError('reopened fresh repair snapshot differs')
    (work/'before.json').write_text(json.dumps(before,indent=2)+'\n')
    reservation=json.loads(checked(b['reservation']).read_text());old=physical.old_tap_names(before,reservation)
    selected=sorted({v['master'] for n,v in before['instances'].items() if n not in old})
    report=physical.apply_floorplan(design,db,reservation,json.loads(checked(req['contactCatalog']).read_text()),selected,b['tapMaster'],req['tracks'],work/'floorplan-evaluation.json')
    after=insertion.base.snapshot(block)
    (work/'after.json').write_text(json.dumps(after,indent=2)+'\n')
    (work/'floorplan.json').write_text(json.dumps(report,indent=2)+'\n')
    (work/'reservation.json').write_text(json.dumps(report['reservation'],indent=2)+'\n')
    checkpoint=work/'floorplanned.odb';design.writeDb(str(checkpoint));design.writeDef(str(work/'floorplanned.def'))
    tcl.evaluate(design,'write_verilog {'+str(work/'floorplanned.v')+'}',work/'verilog-evaluation.json')
    fresh=odb.dbDatabase.create();odb.read_db(fresh,str(checkpoint));loaded=fresh.getChip().getBlock()
    if insertion.base.snapshot(loaded)!=after:raise ValueError('serialized floorplan identity differs')
    rect=lambda v:[v.xMin(),v.yMin(),v.xMax(),v.yMax()]
    if canonical(geometry(loaded))!=canonical(geometry(block)) or rect(loaded.getDieArea())!=rect(block.getDieArea()):raise ValueError('serialized floorplan geometry differs')
    if report['reservation']['plan'] is not None:physical.taps.audit_reservation(loaded,report['reservation']['plan'])
    if canonical(physical.physical_grid(loaded,fresh.getTech()))!=canonical({k:v for k,v in report['physicalGrid'].items() if k!='tracks'}):raise ValueError('serialized physical track/IO readback differs')
    result=dict(schemaVersion=SCHEMA,status='FLOORPLAN_ONLY_SERIALIZED',request=req_ref,branch=branch,
        policyDigest=req['policyDigest'],sourceCheckpoint=b['checkpoint'],repairReceipt=b['repairReceipt'],
        checkpoint=ref(checkpoint),finalDef=ref(work/'floorplanned.def'),finalVerilog=ref(work/'floorplanned.v'),
        before=ref(work/'before.json'),after=ref(work/'after.json'),floorplan=ref(work/'floorplan.json'),reservation=ref(work/'reservation.json'),
        activity='UNAVAILABLE_AT_STRUCTURAL_STAGE',power='UNAVAILABLE',legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False)
    (work/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(MARKER,flush=True)
    return result

def validate_stage(req,req_ref,branch,work,log,process):
    if (type(process.get('pid')) is not int or process['pid']<=0 or process.get('pgid')!=process['pid']
        or proof.live_group_members(process['pgid'])):raise ValueError('native process identity/group differs')
    if process.get('argv')!=argv(req,req_ref,branch,work) or process.get('exitCode')!=0 or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]:
        raise ValueError('native floorplan invocation/completion/cleanup differs')
    if type(process.get('elapsedSeconds')) not in (int,float) or not math.isfinite(process['elapsedSeconds']) or not 0<=process['elapsedSeconds']<=63:raise ValueError('floorplan native elapsed differs')
    r=json.loads((work/'result.json').read_text());b=req['branches'][branch]
    if (r.get('schemaVersion')!=SCHEMA or r.get('status')!='FLOORPLAN_ONLY_SERIALIZED' or r.get('request')!=req_ref or r.get('branch')!=branch
        or r.get('policyDigest')!=req['policyDigest'] or r.get('sourceCheckpoint')!=b['checkpoint'] or r.get('repairReceipt')!=b['repairReceipt']
        or any(r.get(k) is not False for k in ('legalPlacement','eligibleForFlow','eligibleForPpa'))
        or r.get('activity')!='UNAVAILABLE_AT_STRUCTURAL_STAGE' or r.get('power')!='UNAVAILABLE' or log.count(MARKER)!=1):raise ValueError('floorplan completion/scope differs')
    for k in ('checkpoint','finalDef','finalVerilog','before','after','floorplan','reservation'):proof.owned(r[k],work)
    if r['checkpoint']['path']!=str(work/'floorplanned.odb') or json.loads(checked(r['before']).read_text())!=json.loads(checked(b['after']).read_text()):raise ValueError('floorplan input/output path differs')
    report=json.loads(checked(r['floorplan']).read_text());before=json.loads(checked(r['before']).read_text());after=json.loads(checked(r['after']).read_text())
    if json.loads(checked(r['reservation']).read_text())!=report['reservation']:raise ValueError('new reservation artifact differs')
    reservation=json.loads(checked(b['reservation']).read_text());old=physical.old_tap_names(before,reservation)
    new=set() if report['reservation']['plan'] is None else {i['name'] for i in report['reservation']['plan']['insertions']}
    if report.get('policy')!=physical.POLICY or report.get('policyDigest')!=req['policyDigest'] or report.get('identity')!=physical.audit_identity(before,after,old,new):raise ValueError('floorplan identity report differs')
    if (report.get('status')!='REFLOORPLANNED_UNPLACED_DERIVATIVE'
        or report.get('removedOldTapNames')!=sorted(old)
        or report.get('trackReplacement',{}).get('status')!='OLD_GRIDS_DESTROYED_BEFORE_BOUND_MAKE_TRACKS'
        or report.get('trackReplacement',{}).get('afterReset')!={}
        or any(report.get(k) is not False for k in ('legalPlacement','eligibleForFlow','eligibleForPpa','bodyDistanceQualification'))):raise ValueError('floorplan physical regeneration scope differs')
    return r

def verify_lease(req_ref,lease_ref,output,affinity):
    l=json.loads(checked(lease_ref).read_text())
    want=dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-repaired-area-floorplan-v1',plan=req_ref,planSha256=req_ref['sha256'],output=str(Path(output).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,wallSeconds=300,maxSeconds=300,noRetry=True)
    if any(type(l.get(k)) is not type(v) or l.get(k)!=v for k,v in want.items()) or type(l.get('cpu')) is not int or set(affinity)!={l['cpu']}:raise ValueError('floorplan scheduler lease/affinity differs')
    return l

def execute(req_ref,lease_ref,output):
    import cts_checkpoint_v2 as cts
    started=time.monotonic();req=json.loads(checked(req_ref).read_text());recheck(req)
    if str(Path(output))!=req['nativeRoot']:raise ValueError('exclusive output root differs')
    preflight=time.monotonic()-started
    verify_lease(req_ref,lease_ref,output,os.sched_getaffinity(0));work=Path(output);work.mkdir(parents=True,exist_ok=False)
    result=dict(schemaVersion=SCHEMA,status='FAILED',request=req_ref,lease=lease_ref,stageInput=req['stageInput'],runId=req['runId'],recipe=req['recipe'],commonLockSha256=req['commonLockSha256'],predecessor=req['predecessor'],branches={},preflightSeconds=preflight,eligibleForFlow=False,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
            checked(req_ref);checked(lease_ref);recheck(req)
            folder=work/branch;log=work/(branch+'.log');p={};result['branches'][branch]=dict(status='FAILED',process=p)
            remaining=297-(time.monotonic()-started)
            if remaining<=3:raise TimeoutError('floorplan inclusive budget exhausted')
            cts.run_native(argv(req,req_ref,branch,folder),log,min(60,remaining-3),p)
            actual=validate_stage(req,req_ref,branch,folder,log.read_text(),p)
            item=dict(status='FLOORPLAN_ONLY_SERIALIZED',process=p,result=ref(folder/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log))
            seal=work/(branch+'-receipt.json');seal.write_text(json.dumps(item,indent=2)+'\n');item['seal']=ref(seal);result['branches'][branch]=item
        result['status']='PAIRED_FLOORPLAN_ONLY_SERIALIZED'
    except BaseException as error:result['error']=type(error).__name__+': '+str(error);raise
    finally:
        postflight=time.monotonic()
        try:checked(req_ref);checked(lease_ref);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['postflightSeconds']=time.monotonic()-postflight
        result['elapsedSeconds']=time.monotonic()-started
        if result['elapsedSeconds']>300:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[]
        for p in sorted(work.rglob('*')):
            if p.is_file():
                try:result['retainedFiles'].append(ref(p))
                except BaseException as error:result.update(status='FAILED',retentionError=str(error))
        flow.write_new(work/'receipt.json',result)
    if result['status']!='PAIRED_FLOORPLAN_ONLY_SERIALIZED':raise RuntimeError('floorplan stage integrity/deadline failed')
    return result



@proof.stage_verifier('floorplan')
def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);request=receipt['request'];req=read(request);recheck(req)
    out=Path(req['nativeRoot'])
    if checked(receipt_ref)!=out/'receipt.json':raise ValueError('receipt ownership differs')
    lease=read(receipt['lease']);verify_lease(request,receipt['lease'],out,{lease['cpu']})
    expected=dict(schemaVersion=SCHEMA,status='PAIRED_FLOORPLAN_ONLY_SERIALIZED',stageInput=stage_input,
        runId=req['runId'],recipe=req['recipe'],commonLockSha256=req['commonLockSha256'],
        predecessor=req['predecessor'],inputsUnchanged=True,eligibleForFlow=False,eligibleForPpa=False)
    if req['stageInput']!=stage_input or any(receipt.get(k)!=v for k,v in expected.items()):raise ValueError('fresh floorplan pair identity/completion differs')
    elapsed=receipt.get('elapsedSeconds')
    if type(elapsed) not in (int,float) or not math.isfinite(elapsed) or not 0<=elapsed<=300:raise ValueError('paired resource bound differs')
    if set(receipt.get('branches',{}))!=set(proof.BRANCHES):raise ValueError('both actual branches required')
    branches={}
    for name in proof.BRANCHES:
        item=receipt['branches'][name];work=out/name
        expected_seal={k:v for k,v in item.items() if k!='seal'}
        if item.get('status')!='FLOORPLAN_ONLY_SERIALIZED' or read(item['seal'])!=expected_seal:raise ValueError('branch seal differs')
        if item['result']!=ref(work/'result.json') or item['nativeLog']!=ref(out/(name+'.log')):raise ValueError('native artifact ownership differs')
        proof.owned(item['seal'],out)
        actual=validate_stage(req,request,name,work,checked(item['nativeLog']).read_text(),item['process'])
        if item['checkpoint']!=actual['checkpoint']:raise ValueError('paired checkpoint differs')
        branches[name]=actual
    for r in receipt['retainedFiles']:proof.owned(r,out)
    checked(request);checked(receipt_ref);checked(receipt['lease']);recheck(req)
    return dict(schemaVersion=SCHEMA,status='AUTHENTICATED_FRESH_FLOORPLAN_PAIR',request=request,
        receipt=receipt_ref,stageInput=stage_input,effective=req['effective'],branches=branches,
        eligibleForFlow=False,eligibleForPpa=False,nextStage='fresh placement-lineage wrapper required; legacy placement unsupported')


if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='check' and not args:recheck(read(r));print('READY_NO_NATIVE')
    elif action=='native' and len(args)==2:native(r,*args)
    elif action=='execute' and len(args)==3:execute(r,dict(path=args[0],sha256=args[1]),args[2])
    else:raise ValueError('invalid fresh floorplan invocation')
