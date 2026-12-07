"""Authenticate the one installed measured-merge parser observation."""
import json,math
import common_prects_data_repair_v1 as base
import repair_model_parse_run_v2 as runner
import repair_model_parse_v3 as parser
import common_eda_units_v1 as units


def verify(receipt_ref,binding_ref):
    r=json.loads(base.checked(receipt_ref).read_text())
    if (r.get('status')!='RETAINED_MERGED_MODEL_PARSE_VERIFIED'
        or r.get('inputsUnchanged') is not True or r.get('eligibleForFlow') is not False
        or r.get('eligibleForPpa') is not False):
        raise ValueError('actual parser completion/integrity unavailable')
    plan=json.loads(base.checked(r['plan']).read_text());runner.recheck(plan)
    if plan['binding']!=binding_ref:raise ValueError('parser model binding differs')
    if (plan.get('nativeSeconds'),plan.get('cleanupSeconds'),plan.get('wallSeconds'))!=(30,3,120):
        raise ValueError('parser declared bounds differ')
    lease=json.loads(base.checked(r['lease']).read_text())
    runner.verify_lease(r['plan'],r['lease'],plan['output'],{lease['cpu']})
    p=r['process']
    expected=[plan['openroad']['path'],'-no_init','-exit',plan['tcl']['path']]
    if (p.get('argv')!=expected or p.get('exitCode')!=0 or p.get('groupAbsent') is not True
        or p.get('liveMembers')!=[] or type(p.get('pid')) is not int
        or p['pid']<=0 or p.get('pgid')!=p['pid']):
        raise ValueError('parser invocation/exit/group proof differs')
    for value,limit in [(p.get('elapsedSeconds'),33),(r.get('elapsedSeconds'),120)]:
        if type(value) not in (float,int) or not math.isfinite(value) or not 0<=value<=limit:
            raise ValueError('parser actual resource bound differs')
    text=base.checked(r['nativeLog']).read_text()
    if r.get('observation')!=parser.verify(text,plan['library']):
        raise ValueError('actual parser observation differs')
    if r.get('unitScalesSi')!=units.record(text,'ACG_MODEL_UNITS_UNITS',units.SCALES):
        raise ValueError('actual parser units differ')
    units.record(text,'ACG_MODEL_UNITS_ROUNDTRIP',[1.]*8)
    for item in r.get('retainedFiles',[]):base.checked(item)
    return dict(status='AUTHENTICATED_INSTALLED_MERGED_MODEL_PARSE',
        receipt=receipt_ref,plan=r['plan'],binding=binding_ref,library=plan['library'],
        nativeLog=r['nativeLog'],eligibleForPpa=False)

