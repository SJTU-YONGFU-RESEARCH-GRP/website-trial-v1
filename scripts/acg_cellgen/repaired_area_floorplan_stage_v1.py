"""Source-bound floorplan-only derivative of sealed paired V4 insertions.
No insertion, placement, CTS, routes or activity. Native requires separately
frozen request, scheduler lease and installed fixture; no implicit native GO.
"""
import json,time,os
from pathlib import Path
import common_prects_data_repair_v4 as insertion
import repaired_area_floorplan_v1 as physical
from physical_bringup_placement import geometry
ref,checked,digest=insertion.ref,insertion.checked,insertion.digest
SCHEMA='acg.repaired-area-floorplan-stage.v1'
BOUNDS=dict(nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,serialCalls=2,wallSeconds=300,threads=1,noRetry=True)
MARKER='ACG_REPAIRED_AREA_FLOORPLAN_SERIALIZED'
TRACK_SOURCE='/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/make_tracks.tcl'
canonical=lambda x:json.loads(json.dumps(x,allow_nan=False))

def closure():
    return insertion.closure()+[ref(insertion.__file__),ref(physical.__file__),ref(__file__)]

def prepare(insertion_request,insertion_receipt,tracks,fixture_receipt,output):
    r=json.loads(checked(insertion_request).read_text());effective=insertion.recheck(r)
    pair=json.loads(checked(insertion_receipt).read_text())
    if pair.get('status')!='PAIRED_INSERTION_ONLY_EXPERIMENT' or pair.get('request')!=insertion_request or pair.get('inputsUnchanged') is not True:
        raise ValueError('complete exact paired V4 insertion required')
    replay=json.loads(checked(effective['replayPlan']).read_text())
    branches={}
    for b in ('reference','treatment'):
        seal=pair['branches'][b]['seal'];actual=insertion.verify_insertion(insertion_request,b,seal)
        if pair['branches'][b]['checkpoint']!=actual['checkpoint']:raise ValueError('paired insertion checkpoint differs')
        branches[b]=dict(insertionSeal=seal,checkpoint=actual['checkpoint'],after=actual['after'],
            reservation=effective['branches'][b]['reservation'],tapMaster=replay['branches'][b]['tapMaster'])
    req=dict(schemaVersion=SCHEMA,status='PREPARED_FLOORPLAN_ONLY',insertionRequest=insertion_request,
        insertionReceipt=insertion_receipt,branches=branches,effectiveRequest=r['effectiveRequest'],
        contactCatalog=replay['contactCatalog'],tracks=tracks,installedFixture=fixture_receipt,openroad=r['openroad'],
        source=ref(__file__),sources=closure(),policy=physical.POLICY,policyDigest=digest(physical.POLICY),
        bounds=BOUNDS,eligibleForFlow=False,eligibleForPpa=False)
    recheck(req,deep=False);out=Path(output);out.parent.mkdir(parents=True,exist_ok=False)
    out.write_text(json.dumps(req,indent=2)+'\n');return ref(out)

def recheck(req,deep=True):
    from measured_characterization_v1 import references
    if (req.get('schemaVersion')!=SCHEMA or req.get('status')!='PREPARED_FLOORPLAN_ONLY'
        or req.get('source')!=ref(__file__) or req.get('sources')!=closure()
        or req.get('policy')!=physical.POLICY or req.get('policyDigest')!=digest(physical.POLICY)
        or req.get('bounds')!=BOUNDS or req.get('eligibleForFlow') is not False or req.get('eligibleForPpa') is not False):
        raise ValueError('floorplan source/policy/scope/bounds differ')
    if req.get('tracks')!=ref(TRACK_SOURCE):raise ValueError('exact original pinned track source required')
    for r in references(req):checked(r)
    verify_fixture(req['installedFixture'],req['openroad'])
    old=json.loads(checked(req['insertionRequest']).read_text());effective=insertion.recheck(old,deep=deep)
    pair=json.loads(checked(req['insertionReceipt']).read_text())
    if pair.get('status')!='PAIRED_INSERTION_ONLY_EXPERIMENT' or pair.get('request')!=req['insertionRequest'] or pair.get('inputsUnchanged') is not True:
        raise ValueError('paired insertion authority differs')
    replay=json.loads(checked(effective['replayPlan']).read_text())
    if req['effectiveRequest']!=old['effectiveRequest'] or req['openroad']!=old['openroad'] or req['contactCatalog']!=replay['contactCatalog']:
        raise ValueError('inherited model/runtime/contact catalog differs')
    for b in ('reference','treatment'):
        v=req['branches'][b];seal=pair['branches'][b]['seal'];actual=insertion.verify_insertion(req['insertionRequest'],b,seal)
        expected=dict(insertionSeal=seal,checkpoint=actual['checkpoint'],after=actual['after'],
            reservation=effective['branches'][b]['reservation'],tapMaster=replay['branches'][b]['tapMaster'])
        if v!=expected:raise ValueError('floorplan source branch differs')
    return effective

def verify_fixture(receipt_ref,openroad):
    from measured_characterization_v1 import references
    tiny=Path(__file__).with_name('repaired_area_floorplan_tiny_v1.py')
    receipt=json.loads(checked(receipt_ref).read_text());plan_ref=receipt['plan'];plan=json.loads(checked(plan_ref).read_text())
    for r in references(plan):checked(r)
    if (plan.get('schemaVersion')!='acg.repaired-area-floorplan-tiny.v1'
        or plan.get('sources')!=closure()+[ref(tiny)] or plan.get('policy')!=physical.POLICY
        or plan.get('openroad')!=openroad or plan.get('tracks')!=ref(TRACK_SOURCE)
        or receipt.get('status')!='PASS' or receipt.get('inputsUnchanged') is not True):raise ValueError('installed fixture source/policy/completion differs')
    lease=json.loads(checked(receipt['lease']).read_text())
    expected=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-area-floorplan-tiny-v1',plan=plan_ref,planSha256=plan_ref['sha256'],output=str(Path(receipt_ref['path']).parent),threads=1,serialCalls=1,nativeSecondsPerCall=[30],cleanupSecondsPerCall=3,wallSeconds=90,maxSeconds=90,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in expected.items()) or type(lease.get('cpu')) is not int:raise ValueError('installed fixture allocation differs')
    command=[openroad['path'],'-no_init','-exit','-python',str(tiny),'native',plan_ref['path'],plan_ref['sha256']]
    p=receipt.get('process',{})
    if (p.get('argv')!=command or p.get('exitCode')!=0 or p.get('groupAbsent') is not True
        or p.get('liveMembers')!=[] or not 0<=p.get('elapsedSeconds',999)<=33):raise ValueError('installed fixture process differs')
    if checked(receipt['nativeLog']).read_text().count('ACG_REPAIRED_AREA_FLOORPLAN_TINY_PASS')!=1:raise ValueError('installed fixture completion marker differs')
    actual=json.loads(checked(receipt['nativeReceipt']).read_text())
    if actual.get('status')!='PASS' or actual.get('plan')!=plan_ref or actual.get('branches')!=receipt.get('branches'):raise ValueError('installed fixture readback differs')
    for b in ('reference','treatment'):
        audit=json.loads(checked(actual['branches'][b]).read_text())
        report=audit['report']
        if audit.get('status')!='PASS' or audit.get('branch')!=b or report['trackReplacement']['afterReset']!={} or not report['trackReplacement']['before']:raise ValueError('installed fixture replacement witness differs')
    return receipt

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
    design.readLiberty(str(checked(original['library'])))
    tcl.evaluate(design,'set_thread_count 1\n'+units.normalize_tcl('ACG_FLOORPLAN_UNITS'),work/'units-evaluation.json')
    block=design.getBlock();db=block.getDb();before=insertion.base.snapshot(block)
    if before!=json.loads(checked(b['after']).read_text()):raise ValueError('reopened V4 insertion snapshot differs')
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
        policyDigest=req['policyDigest'],sourceCheckpoint=b['checkpoint'],insertionSeal=b['insertionSeal'],
        checkpoint=ref(checkpoint),finalDef=ref(work/'floorplanned.def'),finalVerilog=ref(work/'floorplanned.v'),
        before=ref(work/'before.json'),after=ref(work/'after.json'),floorplan=ref(work/'floorplan.json'),reservation=ref(work/'reservation.json'),
        activity='UNAVAILABLE_AT_STRUCTURAL_STAGE',power='UNAVAILABLE',legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False)
    (work/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(MARKER,flush=True)
    return result

def validate_stage(req,req_ref,branch,work,log,process):
    if process.get('argv')!=argv(req,req_ref,branch,work) or process.get('exitCode')!=0 or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]:
        raise ValueError('native floorplan invocation/completion/cleanup differs')
    if not 0<=process.get('elapsedSeconds',float('inf'))<=63:raise ValueError('floorplan native elapsed differs')
    r=json.loads((work/'result.json').read_text());b=req['branches'][branch]
    if (r.get('schemaVersion')!=SCHEMA or r.get('status')!='FLOORPLAN_ONLY_SERIALIZED' or r.get('request')!=req_ref or r.get('branch')!=branch
        or r.get('policyDigest')!=req['policyDigest'] or r.get('sourceCheckpoint')!=b['checkpoint'] or r.get('insertionSeal')!=b['insertionSeal']
        or any(r.get(k) is not False for k in ('legalPlacement','eligibleForFlow','eligibleForPpa'))
        or r.get('activity')!='UNAVAILABLE_AT_STRUCTURAL_STAGE' or r.get('power')!='UNAVAILABLE' or log.count(MARKER)!=1):raise ValueError('floorplan completion/scope differs')
    for k in ('checkpoint','finalDef','finalVerilog','before','after','floorplan','reservation'):checked(r[k])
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
    want=dict(schemaVersion='acg.scheduler.allocation.v1',task='repaired-area-floorplan-v1',plan=req_ref,planSha256=req_ref['sha256'],output=str(Path(output).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,wallSeconds=300,maxSeconds=300,noRetry=True)
    if any(type(l.get(k)) is not type(v) or l.get(k)!=v for k,v in want.items()) or type(l.get('cpu')) is not int or set(affinity)!={l['cpu']}:raise ValueError('floorplan scheduler lease/affinity differs')
    return l

def execute(req_ref,lease_ref,output):
    import cts_checkpoint_v2 as cts
    started=time.monotonic();req=json.loads(checked(req_ref).read_text());recheck(req)
    preflight=time.monotonic()-started
    verify_lease(req_ref,lease_ref,output,os.sched_getaffinity(0));work=Path(output);work.mkdir(parents=True,exist_ok=False)
    result=dict(schemaVersion=SCHEMA,status='FAILED',request=req_ref,lease=lease_ref,branches={},preflightSeconds=preflight,eligibleForFlow=False,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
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
        result['retainedFiles']=[ref(p) for p in sorted(work.rglob('*')) if p.is_file()]
        (work/'receipt.json').write_text(json.dumps(result,indent=2)+'\n')
    if result['status']!='PAIRED_FLOORPLAN_ONLY_SERIALIZED':raise RuntimeError('floorplan stage integrity/deadline failed')
    return result

if __name__=='__main__':
    import sys
    action,path,sha,*rest=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='native' and len(rest)==2:native(r,*rest)
    elif action=='execute' and len(rest)==3:execute(r,dict(path=rest[0],sha256=rest[1]),rest[2])
    elif action=='check' and not rest:recheck(json.loads(checked(r).read_text()));print('READY_NO_NATIVE')
    else:raise ValueError('invalid stage invocation')
