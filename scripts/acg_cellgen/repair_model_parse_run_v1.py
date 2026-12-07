"""One bounded installed parse of the actual merged diagnostic library."""
import json, os, sys, time
from pathlib import Path
import common_prects_data_repair_v1 as repair
import repair_model_parse_v1 as parser
import common_eda_units_v1 as units
import cts_checkpoint_v2 as cts


def recheck(plan):
    from measured_characterization_v1 import references
    for item in references(plan): repair.checked(item)
    if plan['schemaVersion']!='acg.repair-model-parse.v1' or plan['runner']!=repair.ref(__file__) or plan['parser']!=repair.ref(parser.__file__):
        raise ValueError('parser execution source differs')
    if plan['sources']!=repair.helper_sources(): raise ValueError('helper closure differs')
    repair.validate_model(plan['descriptor'],plan['library'],plan['originalLibrary'])
    if repair.checked(plan['tcl']).read_text()!=parser.render(plan['library']): raise ValueError('rendered actual parser differs')


def verify_lease(plan_ref,lease_ref,out,affinity):
    lease=json.loads(repair.checked(lease_ref).read_text())
    want=dict(schemaVersion='acg.scheduler.allocation.v1',task='repair-model-parse-v1',
        plan=plan_ref,planSha256=plan_ref['sha256'],output=str(Path(out).resolve()),
        threads=1,serialCalls=1,nativeSecondsPerCall=30,cleanupSecondsPerCall=3,
        wallSeconds=35,maxSeconds=35,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in want.items()):
        raise ValueError('lease exact identity/budgets differ')
    if type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}: raise ValueError('actual singleton differs')
    return lease


def execute(plan_ref,lease_ref,out):
    start=time.monotonic();plan=json.loads(repair.checked(plan_ref).read_text())
    verify_lease(plan_ref,lease_ref,out,os.sched_getaffinity(0));recheck(plan)
    work=Path(out);work.mkdir(parents=True,exist_ok=False)
    result=dict(status='FAILED',plan=plan_ref,lease=lease_ref,process={},eligibleForFlow=False,eligibleForPpa=False)
    try:
        log=work/'native.log';argv=[plan['openroad']['path'],'-no_init','-exit',plan['tcl']['path']]
        cts.run_native(argv,log,min(30,32-(time.monotonic()-start)),result['process'])
        result['observation']=parser.verify(log.read_text(),plan['library'])
        result['unitScalesSi']=units.record(log.read_text(),'ACG_MODEL_UNITS_UNITS',units.SCALES)
        units.record(log.read_text(),'ACG_MODEL_UNITS_ROUNDTRIP',[1.]*8)
        result.update(status='INSTALLED_MERGED_MODEL_PARSED',nativeLog=repair.ref(log),
            exactSourceTables='authenticated by merged/source body and template equality; native parser accepts source',
            centerInterpolationWitness=json.loads(repair.checked(plan['descriptor']).read_text())['centerInterpolationWitness'])
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error)
        raise
    finally:
        try:
            repair.checked(plan_ref);repair.checked(lease_ref);recheck(plan);result['inputsUnchanged']=True
        except BaseException as error:
            result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>35:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[repair.ref(p) for p in work.rglob('*') if p.is_file()]
        (work/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status']!='INSTALLED_MERGED_MODEL_PARSED':raise RuntimeError('final integrity/deadline failed')
    return result


if __name__=='__main__':
    if len(sys.argv)!=6:raise SystemExit('plan SHA lease SHA fresh-output')
    execute(dict(path=sys.argv[1],sha256=sys.argv[2]),dict(path=sys.argv[3],sha256=sys.argv[4]),sys.argv[5])
