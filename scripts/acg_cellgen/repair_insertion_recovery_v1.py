"""Fresh read-only audit of a checkpoint retained by a timed-out insertion.
The historical failed native invocation is never promoted to success.
"""
import copy
import json
import os
import time
from pathlib import Path
import common_prects_data_repair_v1 as base
import common_prects_data_repair_v2 as split
from measured_characterization_v1 import references

ref, checked, digest = base.ref, base.checked, base.digest
SCHEMA = 'acg.recovered-repair-insertion.v1'
BOUNDS = dict(nativeSeconds=300, cleanupSeconds=3, wallSeconds=420, threads=1, noRetry=True)


def validate_failed(plan):
    failed=json.loads(checked(plan['failedReceipt']).read_text())
    req=json.loads(checked(plan['originalRequest']).read_text())
    if failed.get('status')!='FAILED' or failed.get('request')!=plan['originalRequest'] or failed.get('inputsUnchanged') is not True:
        raise ValueError('historical failure identity differs')
    entry=failed['branches'].get(plan['branch'],{})
    if entry.get('status')!='FAILED' or set(entry.get('stages',{}))!={'insert'}:
        raise ValueError('expected insertion-only historical failure')
    process=entry['stages']['insert']['process']
    work=Path(plan['checkpoint']['path']).parent
    if process.get('argv')!=split.stage_argv(req,plan['originalRequest'],plan['branch'],'insert',work):
        raise ValueError('historical insertion argv differs')
    if process.get('groupAbsent') is not True or process.get('liveMembers')!=[] or process.get('exitCode')==0 or 'TimeoutExpired:' not in failed.get('error',''):
        raise ValueError('historical timeout/cleanup unavailable')
    inventory=failed.get('retainedFiles',[])
    if any(plan[k] not in inventory for k in ('checkpoint','before','after','historicalLog')):
        raise ValueError('checkpoint/snapshots absent from failed receipt inventory')
    for key in ('checkpoint','before','after','historicalLog'): checked(plan[key])
    return failed


def prepare(request_ref, failed_ref, branch, output):
    req=json.loads(checked(request_ref).read_text())
    effective=split.recheck(req)
    if branch not in ('reference','treatment'): raise ValueError('invalid branch')
    path=Path(output); path.mkdir(parents=True,exist_ok=False)
    effective_path=path/'effective-request.json'
    effective_path.write_text(json.dumps(effective,indent=2)+'\n')
    work=Path(failed_ref['path']).parent/(branch+'-insert')
    plan=dict(schemaVersion=SCHEMA, originalRequest=request_ref, failedReceipt=failed_ref,
        branch=branch, effectiveRequest=ref(effective_path), checkpoint=ref(work/'repair-design.odb'),
        before=ref(work/'before.json'),after=ref(work/'after.json'),
        historicalLog=ref(work.parent/(branch+'-insert.log')), source=ref(__file__),
        sources=split.closure()+[ref(__file__)], bounds=BOUNDS,
        originalNativeStatus='TIMEOUT', eligibleForFlow=False,eligibleForPpa=False)
    validate_failed(plan)
    (path/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
    return ref(path/'plan.json')


def recheck(plan, deep=True):
    if (plan.get('schemaVersion')!=SCHEMA or plan.get('source')!=ref(__file__)
        or plan.get('sources')!=split.closure()+[ref(__file__)] or plan.get('bounds')!=BOUNDS
        or plan.get('originalNativeStatus')!='TIMEOUT'
        or plan.get('eligibleForFlow') is not False or plan.get('eligibleForPpa') is not False):
        raise ValueError('recovery source/bounds/scope differs')
    for item in references(plan): checked(item)
    validate_failed(plan)
    effective=json.loads(checked(plan['effectiveRequest']).read_text())
    if deep and split.recheck(json.loads(checked(plan['originalRequest']).read_text()))!=effective:
        raise ValueError('effective request differs from authenticated original request')
    return effective


def native(plan_ref, output):
    from openroad import Tech, Design
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    plan=json.loads(checked(plan_ref).read_text())
    # Full nested model/receipt verification belongs to the controller, before
    # and after this call. Native verifies the same immutable direct references.
    effective=recheck(plan,deep=False); branch=plan['branch']; b=effective['branches'][branch]
    out=Path(output); out.mkdir(parents=True,exist_ok=False)
    timings={}
    def step(name,fn):
        started=time.monotonic(); print('ACG_RECOVERY_NATIVE_BEGIN '+name,flush=True)
        value=fn(); timings[name]=time.monotonic()-started
        (out/'timings.json').write_text(json.dumps(timings,indent=2)+'\n')
        print('ACG_RECOVERY_NATIVE_END '+name+' '+str(timings[name]),flush=True)
        return value
    technology=Tech(); design=Design(technology)
    step('read_checkpoint',lambda:design.readDb(str(checked(plan['checkpoint']))))
    for item in b['additionalLefs']: technology.readLef(str(checked(item)))
    load='set_thread_count 1\nread_liberty '+cts.quote(checked(b['library']))+'\n'
    step('load_library',lambda:tcl.evaluate(design,load,out/'load-evaluation.json'))
    step('restore',lambda:tcl.evaluate(design,base.render_restore(effective,branch),out/'restore-evaluation.json'))
    block=design.getBlock()
    before=json.loads(checked(plan['before']).read_text())
    expected=json.loads(checked(plan['after']).read_text())
    actual=step('snapshot',lambda:base.snapshot(block))
    if actual!=expected: raise ValueError('retained checkpoint differs from failed after snapshot')
    if any(actual['instances'][name]['pg']!=old['pg'] for name,old in before['instances'].items()):
        raise ValueError('original typed PG assignment changed')
    topology=step('topology',lambda:base.audit_topology(before,actual,b['roles']['cts_buffer'][0],b['roles']['cts_buffer'][1],set(b['allowedMasters'])))
    reservation=json.loads(checked(b['reservation']).read_text())
    if reservation['plan'] is not None: step('fixed_taps',lambda:taps.audit_reservation(block,reservation['plan']))
    spec=copy.deepcopy(b['masterSpec'])
    if reservation['plan'] is not None:
        m=reservation['actualTapMaster']
        spec[m['name']]=dict(sizeUm=[m['width']/reservation['dbu'],m['height']/reservation['dbu']],pins=sorted(m['pg']))
    step('master_guard',lambda:tcl.evaluate(design,cts.inventory_tcl(spec),out/'masters-evaluation.json'))
    step('units',lambda:tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'units-evaluation.json'))
    result=dict(schemaVersion=SCHEMA,status='FRESH_RETAINED_INSERTION_AUDIT_ONLY',
        plan=plan_ref,branch=branch,originalRequest=plan['originalRequest'],failedReceipt=plan['failedReceipt'],
        originalNativeStatus='TIMEOUT',checkpoint=plan['checkpoint'],before=plan['before'],after=plan['after'],
        topology=topology,typedPgInventoryDigest=digest({n:v['pg'] for n,v in actual['instances'].items()}),
        unboundPgPins=sum(p['net'] is None for v in actual['instances'].values() for p in v['pg'].values()),
        activity='UNAVAILABLE_NOT_VALIDATED_AT_RECOVERY',power='UNAVAILABLE',policyDigest=json.loads(checked(plan['originalRequest']).read_text())['policyDigest'],
        legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False)
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print('ACG_RECOVERED_INSERTION_AUDIT_COMPLETE',flush=True)


def verify_observation(plan, log):
    import common_eda_units_v1 as units
    if log.count('ACG_RECOVERED_INSERTION_AUDIT_COMPLETE')!=1: raise ValueError('recovery incomplete')
    return dict(units=units.verify(log),
        activity='UNAVAILABLE_NOT_VALIDATED_AT_RECOVERY',power='UNAVAILABLE')


def verify_lease(plan_ref,lease_ref,output):
    lease=json.loads(checked(lease_ref).read_text())
    wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-insertion-recovery-v1',
        plan=plan_ref,planSha256=plan_ref['sha256'],output=str(Path(output).resolve()),threads=1,
        serialCalls=1,nativeSecondsPerCall=300,cleanupSecondsPerCall=3,wallSeconds=420,maxSeconds=420,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()):
        raise ValueError('recovery scheduler identity/bounds differ')
    if type(lease.get('cpu')) is not int or os.sched_getaffinity(0)!={lease['cpu']}:
        raise ValueError('recovery actual singleton affinity differs')
    return lease


def execute(plan_ref,lease_ref,output):
    import cts_checkpoint_v2 as cts
    started=time.monotonic(); plan=json.loads(checked(plan_ref).read_text())
    recheck(plan); verify_lease(plan_ref,lease_ref,output)
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    receipt=dict(schemaVersion=SCHEMA,status='FAILED',plan=plan_ref,lease=lease_ref,
        originalNativeStatus='TIMEOUT',eligibleForFlow=False,eligibleForPpa=False)
    try:
        argv=[json.loads(checked(plan['originalRequest']).read_text())['openroad']['path'],
            '-no_init','-exit','-python',str(Path(__file__).resolve()),'native',
            plan_ref['path'],plan_ref['sha256'],str(out/'native')]
        log=out/'native.log'; process={}
        receipt['process']=process
        cts.run_native(argv,log,300,process)
        text=log.read_text(); observation=verify_observation(plan,text)
        result_ref=ref(out/'native/result.json')
        result=json.loads(checked(result_ref).read_text())
        if result.get('plan')!=plan_ref or result.get('checkpoint')!=plan['checkpoint'] or result.get('status')!='FRESH_RETAINED_INSERTION_AUDIT_ONLY':
            raise ValueError('fresh audit result differs')
        receipt.update(status='STRUCTURAL_INSERTION_RECOVERED',result=result_ref,
            checkpoint=plan['checkpoint'],nativeLog=ref(log),observation=observation,
            historicalFailure=plan['failedReceipt'],originalRequest=plan['originalRequest'],
            scope='structural read-only audit; historical TIMEOUT retained; activity/power unavailable; placement not legal')
    except Exception as error:
        receipt['error']=type(error).__name__+': '+str(error)
    finally:
        try: recheck(plan); receipt['inputsUnchanged']=True
        except Exception as error: receipt.update(status='FAILED',inputsUnchanged=False,postcheckError=str(error))
        receipt['elapsedSeconds']=time.monotonic()-started
        if receipt['elapsedSeconds']>420: receipt.update(status='FAILED',deadlineExceeded=True)
        receipt['retainedFiles']=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]
        (out/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
    if receipt['status']!='STRUCTURAL_INSERTION_RECOVERED': raise RuntimeError(receipt.get('error','recovery failed'))
    return receipt


def verify(plan_ref, receipt_ref):
    """Authenticate the new read-only completion; never accept the failed process."""
    plan=json.loads(checked(plan_ref).read_text()); effective=recheck(plan)
    receipt=json.loads(checked(receipt_ref).read_text())
    if (receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='STRUCTURAL_INSERTION_RECOVERED'
        or receipt.get('plan')!=plan_ref or receipt.get('inputsUnchanged') is not True
        or receipt.get('historicalFailure')!=plan['failedReceipt']
        or receipt.get('originalRequest')!=plan['originalRequest']
        or receipt.get('originalNativeStatus')!='TIMEOUT'
        or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False):
        raise ValueError('recovery receipt identity/scope differs')
    lease=json.loads(checked(receipt['lease']).read_text())
    work=Path(receipt_ref['path']).parent
    wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-insertion-recovery-v1',
        plan=plan_ref,planSha256=plan_ref['sha256'],output=str(work.resolve()),threads=1,
        serialCalls=1,nativeSecondsPerCall=300,cleanupSecondsPerCall=3,wallSeconds=420,maxSeconds=420,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()) or type(lease.get('cpu')) is not int:
        raise ValueError('recovery lease differs')
    process=receipt['process']
    argv=[effective['openroad']['path'],'-no_init','-exit','-python',plan['source']['path'],
        'native',plan_ref['path'],plan_ref['sha256'],str(work/'native')]
    if (process.get('argv')!=argv or process.get('exitCode')!=0
        or process.get('groupAbsent') is not True or process.get('liveMembers')!=[]
        or type(process.get('pid')) is not int or process['pid']<=0 or process.get('pgid')!=process['pid']
        or not base.finite(process.get('elapsedSeconds')) or not 0<=process['elapsedSeconds']<=303
        or not base.finite(receipt.get('elapsedSeconds')) or not 0<=receipt['elapsedSeconds']<=420):
        raise ValueError('recovery process/cleanup/bounds differ')
    result=json.loads(checked(receipt['result']).read_text())
    expected=dict(schemaVersion=SCHEMA,status='FRESH_RETAINED_INSERTION_AUDIT_ONLY',plan=plan_ref,
        originalRequest=plan['originalRequest'],failedReceipt=plan['failedReceipt'],branch=plan['branch'],
        originalNativeStatus='TIMEOUT',checkpoint=plan['checkpoint'],before=plan['before'],after=plan['after'],
        legalPlacement=False,eligibleForFlow=False,eligibleForPpa=False,
        activity='UNAVAILABLE_NOT_VALIDATED_AT_RECOVERY',power='UNAVAILABLE')
    if any(result.get(k)!=v for k,v in expected.items()) or receipt.get('checkpoint')!=plan['checkpoint']:
        raise ValueError('recovery actual result differs')
    before=json.loads(checked(plan['before']).read_text()); after=json.loads(checked(plan['after']).read_text())
    b=effective['branches'][plan['branch']]
    topology=base.audit_topology(before,after,b['roles']['cts_buffer'][0],b['roles']['cts_buffer'][1],set(b['allowedMasters']))
    if (result.get('topology')!=topology or result.get('typedPgInventoryDigest')!=digest({n:v['pg'] for n,v in after['instances'].items()})
        or any(after['instances'][n]['pg']!=v['pg'] for n,v in before['instances'].items())):
        raise ValueError('recovery topology/typed PG differs')
    text=checked(receipt['nativeLog']).read_text()
    if verify_observation(plan,text)!=receipt.get('observation'): raise ValueError('recovery observation differs')
    for item in receipt.get('retainedFiles',[]): checked(item)
    return result


if __name__=='__main__':
    import sys
    mode=sys.argv[1]; item=dict(path=sys.argv[2],sha256=sys.argv[3])
    if mode=='native': native(item,sys.argv[4])
    elif mode=='execute': execute(item,dict(path=sys.argv[4],sha256=sys.argv[5]),sys.argv[6])
    else: raise ValueError('unknown mode')
