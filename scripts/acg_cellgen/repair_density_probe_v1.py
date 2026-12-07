"""Read-only paired GPL lower-bound observation on sealed V4 insertions."""
import json, math, os, sys, time
from pathlib import Path
import common_prects_data_repair_v4 as insertion
from physical_bringup_placement import placement_density
ref,checked,digest=insertion.ref,insertion.checked,insertion.digest
SCHEMA='acg.repair-density-probe.v1'
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,wallSeconds=240,threads=1,noRetry=True)
COMMAND='gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0'

def assessment(lower,capacity):
    if type(lower) not in (int,float) or not math.isfinite(lower) or lower<=0:
        raise ValueError('positive finite installed lower bound required')
    occupation=capacity['instanceAreaDbu2']/capacity['rowAreaDbu2']
    result=dict(uniformLowerBound=lower,occupation=occupation,capacity=capacity,
        status='INFEASIBLE_CURRENT_POLICY',density=None,legalPlacement=False,eligibleForPpa=False)
    try:result.update(density=placement_density(lower,occupation),status='ESTIMATOR_ACCEPTS_MARGIN_NOT_PLACEMENT')
    except ValueError as error:result['guardError']=str(error)
    return result

def closure():return insertion.closure()+[ref(__file__)]

def validate_inputs(req,deep=True):
    if (req.get('schemaVersion')!=SCHEMA or req.get('bounds')!=BOUNDS or req.get('command')!=COMMAND
        or req.get('source')!=ref(__file__) or req.get('sources')!=closure()
        or req.get('eligibleForPpa') is not False):raise ValueError('density probe source/policy differs')
    from measured_characterization_v1 import references
    for r in references(req):checked(r)
    prior=json.loads(checked(req['insertionRequest']).read_text())
    effective=insertion.recheck(prior,deep=deep)
    receipt=json.loads(checked(req['insertionReceipt']).read_text())
    if receipt.get('status')!='PAIRED_INSERTION_ONLY_EXPERIMENT' or receipt.get('request')!=req['insertionRequest'] or receipt.get('inputsUnchanged') is not True:
        raise ValueError('paired sealed unchanged insertion required')
    for branch in ('reference','treatment'):
        seal=receipt['branches'][branch]['seal']
        actual=insertion.verify_insertion(req['insertionRequest'],branch,seal)
        if req['branches'][branch]!={'seal':seal,'checkpoint':actual['checkpoint'],'after':actual['after'],'capacity':actual['capacity']}:
            raise ValueError('exact insertion checkpoint/capacity required')
    if req['openroad']!=prior['openroad']:raise ValueError('runtime differs')
    return effective

def prepare(prior_ref,receipt_ref,path):
    prior=json.loads(checked(prior_ref).read_text());insertion.recheck(prior)
    receipt=json.loads(checked(receipt_ref).read_text())
    req=dict(schemaVersion=SCHEMA,insertionRequest=prior_ref,insertionReceipt=receipt_ref,
        source=ref(__file__),sources=closure(),openroad=prior['openroad'],bounds=BOUNDS,command=COMMAND,
        branches={b:{k:receipt['branches'][b][k] for k in ('seal','checkpoint')} for b in ('reference','treatment')},
        eligibleForPpa=False,scope='read-only density estimator; no GPL/DPL/CTS, electrical or geometry mutation')
    for b in req['branches']:
        a=insertion.verify_insertion(prior_ref,b,req['branches'][b]['seal'])
        req['branches'][b].update(after=a['after'],capacity=a['capacity'])
    validate_inputs(req,False);path=Path(path);path.parent.mkdir(parents=True,exist_ok=False)
    path.write_text(json.dumps(req,indent=2)+'\n');return ref(path)

def argv(req,r,branch,out):return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],'native',r['path'],r['sha256'],branch,str(out)]

def native(r,branch,out):
    from openroad import Tech,Design
    import checked_tcl_eval_v1 as tcl
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    req=json.loads(checked(r).read_text());effective=validate_inputs(req,False)
    if branch not in ('reference','treatment'):raise ValueError('unknown branch')
    work=Path(out);work.mkdir(exist_ok=False);b=effective['branches'][branch]
    tech=Tech();design=Design(tech);design.readDb(str(checked(req['branches'][branch]['checkpoint'])))
    for item in b['additionalLefs']:tech.readLef(str(checked(item)))
    tcl.evaluate(design,'set_thread_count 1\nread_liberty '+cts.quote(checked(b['library'])),work/'load.json')
    tcl.evaluate(design,insertion.base.render_restore(effective,branch),work/'restore.json')
    block=design.getBlock();before=insertion.base.snapshot(block)
    if before!=json.loads(checked(req['branches'][branch]['after']).read_text()):raise ValueError('reopened snapshot differs')
    lower=float(tcl.evaluate(design,COMMAND,work/'estimator.json'))
    # Always persist actual returned value, including an infeasible estimate.
    result=assessment(lower,req['branches'][branch]['capacity'])
    (work/'assessment.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if insertion.base.snapshot(block)!=before:raise ValueError('read-only estimator changed snapshot')
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),work/'units.json')
    result.update(schemaVersion=SCHEMA,request=r,branch=branch,checkpoint=req['branches'][branch]['checkpoint'],snapshotUnchanged=True)
    (work/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_REPAIR_DENSITY_READONLY_COMPLETE',flush=True)

def verify_lease(r,l,out,affinity):
    lease=json.loads(checked(l).read_text());wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-density-probe-v1',plan=r,planSha256=r['sha256'],output=str(Path(out).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[60,60],cleanupSecondsPerCall=3,wallSeconds=240,maxSeconds=240,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()) or type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:
        raise ValueError('lease exact task/plan/output/bounds/affinity differs')
    return lease

def execute(r,l,out):
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    start=time.monotonic();req=json.loads(checked(r).read_text());validate_inputs(req);verify_lease(r,l,out,os.sched_getaffinity(0))
    work=Path(out);work.mkdir(exist_ok=False);result=dict(schemaVersion=SCHEMA,status='FAILED',request=r,lease=l,branches={},preflightSeconds=time.monotonic()-start,eligibleForPpa=False)
    try:
        for branch in ('reference','treatment'):
            native_work=work/branch;log=work/(branch+'.log');item={'process':{}};result['branches'][branch]=item
            remaining=237-(time.monotonic()-start)
            if remaining<=3:raise TimeoutError('outer deadline exhausted before native call')
            cts.run_native(argv(req,r,branch,native_work),log,min(60,remaining-3),item['process'])
            actual=json.loads((native_work/'result.json').read_text());text=log.read_text()
            if actual.get('request')!=r or actual.get('branch')!=branch or actual.get('snapshotUnchanged') is not True or text.count('ACG_REPAIR_DENSITY_READONLY_COMPLETE')!=1:
                raise ValueError('actual read-only observation identity differs')
            expected=assessment(actual['uniformLowerBound'],req['branches'][branch]['capacity'])
            if any(actual[k]!=v for k,v in expected.items()):raise ValueError('density assessment differs')
            item.update(result=ref(native_work/'result.json'),nativeLog=ref(log),observation=actual,units=units.verify(text))
        units.compare(result['branches']['reference']['units']['finalWireRcSi'],result['branches']['treatment']['units']['finalWireRcSi'])
        result['status']='PAIRED_READONLY_DENSITY_OBSERVATION'
    except BaseException as error:result['error']=type(error).__name__+': '+str(error);raise
    finally:
        post=time.monotonic()
        try:checked(r);checked(l);validate_inputs(req);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['postflightSeconds']=time.monotonic()-post;result['elapsedSeconds']=time.monotonic()-start
        (work/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')

if __name__=='__main__':
    action=sys.argv[1];r=dict(path=sys.argv[2],sha256=sys.argv[3])
    if action=='native':native(r,sys.argv[4],sys.argv[5])
    elif action=='execute':execute(r,dict(path=sys.argv[4],sha256=sys.argv[5]),sys.argv[6])
    else:raise ValueError('unknown action')
