"""Matched 500 ps/40 fF/fanout20 insertion-only experiment from original ODBs.
Frozen v1 inputs, models and failures remain immutable. No timing/PPA admission.
"""
import copy
import json
import time
import math
import re
from pathlib import Path
import common_prects_data_repair_v1 as base
import tap_reserved_cts_v4 as placement
import repair_timing_model_binding_v1 as model_binding
import repair_model_parse_receipt_v1 as parser_receipt
import common_prects_data_repair_v2 as previous
import repair_insertion_recovery_v1 as recovery
import common_prects_data_repair_v3 as ancestor
from physical_bringup_placement import placement_density

ref, checked, digest = base.ref, base.checked, base.digest
SCHEMA = 'acg.common-prects-data-repair.v4'
BOUNDS = dict(nativeSecondsPerCall=[180,180], cleanupSecondsPerCall=3,
    serialCalls=2, wallSeconds=600, threads=1, noRetry=True)
POLICY = dict(ancestor.POLICY, schemaVersion=SCHEMA,
    maxTransitionNs=0.5, maxCapacitancePf=0.04, maxFanout=20,
    targetRationale='Prospective common project targets; actual BUF timing covers 500 ps/40 fF; 100 ps was not a measured electrical maximum; no power qualification',
    recovery='none; fresh original pre-insertion checkpoints in both branches',
    stageOrder=['reference-insert','treatment-insert'],
    scope='matched prospective insertion-only exploration; not legalization or power qualification',
    capacity='seal each insertion and report area; no placement even if capacity fits')


def closure():
    return ancestor.closure()+[ref(ancestor.__file__),ref(__file__)]


def prepare(base_request, output):
    old=json.loads(checked(base_request).read_text()); ancestor.recheck(old)
    req=dict(schemaVersion=SCHEMA,status='PREPARED_SCOPED_STRUCTURAL_REPAIR',
        baseRequest=base_request,effectiveRequest=old['effectiveRequest'],openroad=old['openroad'],
        policy=POLICY,policyDigest=digest(POLICY),bounds=BOUNDS,source=ref(__file__),sources=closure(),
        eligibleForFlow=False,eligibleForPpa=False)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=False)
    path.write_text(json.dumps(req,indent=2)+'\n');recheck(req,deep=False)
    return ref(path)


def recheck(req,deep=True):
    from measured_characterization_v1 import references
    if (req.get('schemaVersion')!=SCHEMA or req.get('status')!='PREPARED_SCOPED_STRUCTURAL_REPAIR'
        or req.get('policy')!=POLICY or req.get('policyDigest')!=digest(POLICY)
        or req.get('bounds')!=BOUNDS or req.get('source')!=ref(__file__)
        or req.get('sources')!=closure() or req.get('eligibleForFlow') is not False
        or req.get('eligibleForPpa') is not False): raise ValueError('insertion experiment source/policy/bounds differ')
    for item in references(req): checked(item)
    old=json.loads(checked(req['baseRequest']).read_text())
    if old['effectiveRequest']!=req['effectiveRequest'] or old['openroad']!=req['openroad']:
        raise ValueError('original geometry/model/runtime binding differs')
    if deep: ancestor.recheck(old)
    effective=json.loads(checked(req['effectiveRequest']).read_text())
    if effective['openroad']!=req['openroad']: raise ValueError('installed runtime differs')
    return effective


def capacity_record(block, before, after):
    from physical_bringup_placement import geometry
    rows, instances, core=geometry(block)
    area=lambda box:(box[2]-box[0])*(box[3]-box[1])
    row_area=sum(area(r['bbox']) for r in rows)
    if row_area<=0:raise ValueError('actual row capacity unavailable')
    fixed=sum(area(i['bbox']) for i in after['instances'].values() if i['fixed'])
    cell_area=sum(area(i['bbox']) for i in instances)
    old_area=sum(area(i['bbox']) for i in before['instances'].values())
    added=set(after['instances'])-set(before['instances'])
    counts={};statuses={}
    for i in after['instances'].values():
        counts[i['master']]=counts.get(i['master'],0)+1
        statuses[i['status']]=statuses.get(i['status'],0)+1
    return dict(status='OVERFULL_AREA' if cell_area>=row_area else 'AREA_ONLY_NOT_LEGALIZED',
        dbuPerUm=block.getDbUnitsPerMicron(),rowCount=len(rows),rowAreaDbu2=row_area,
        instanceAreaDbu2=cell_area,fixedAreaDbu2=fixed,originalAreaDbu2=old_area,
        addedAreaDbu2=cell_area-old_area,occupation=cell_area/row_area,coreAreaDbu2=area(core),
        insertedInstances=len(added),masters=counts,placementStatuses=statuses,legalPlacement=False,
        eligibleForFlow=False,eligibleForPpa=False)


def insertion_commands(liberty, allowed):
    from cts_checkpoint_v2 import candidate_whitelist_tcl
    return '\n'.join([candidate_whitelist_tcl(liberty, allowed),
        'set_max_transition 0.5 [current_design]', 'set_max_capacitance 0.04 [current_design]',
        'set_max_fanout 20 [current_design]', 'estimate_parasitics -placement',
        'repair_design -verbose'])+'\n'


def constraints_readback(text):
    expected={'set_max_transition':0.5,'set_max_capacitance':0.04,'set_max_fanout':20.0}
    actual={}
    for command,value in expected.items():
        matches=re.findall(r'^'+command+r'\s+(\S+)\s+\[current_design\]\s*$',text,re.M)
        if len(matches)!=1:raise ValueError('actual design constraint missing/duplicate: '+command)
        number=float(matches[0])
        if not math.isfinite(number) or not math.isclose(number,value,rel_tol=1e-5,abs_tol=1e-8):
            raise ValueError('actual design constraint differs: '+command)
        actual[command]=number
    return dict(status='ACTUAL_NATIVE_SDC_EXPORT',values=actual,
        units={'set_max_transition':'ns','set_max_capacitance':'pF','set_max_fanout':'dimensionless'},
        scope='project exploration targets, not measured electrical maxima')


def preserve_original_pg(before,after):
    if any(n not in after['instances'] or after['instances'][n]['pg']!=v['pg']
        for n,v in before['instances'].items()):
        raise ValueError('original typed PG assignment changed')


def placement_identity(before, after):
    if before['terminals'] != after['terminals'] or set(before['instances']) != set(after['instances']):
        raise ValueError('placement changed signal netlist/instance inventory')
    for name, old in before['instances'].items():
        new = after['instances'][name]
        if any(new[k] != old[k] for k in ('master','fixed','pg')) or (old['fixed'] and new != old):
            raise ValueError('placement changed master/fixed instance/typed PG')
    return dict(status='EXACT_SIGNAL_AND_MASTER_IDENTITY_FIXED_GEOMETRY_PRESERVED',
        instances=len(before['instances']))


def stage_argv(req, req_ref, branch, stage, output, insertion=None):
    argv = [req['openroad']['path'], '-no_init', '-exit', '-python',
        req['source']['path'], 'native', req_ref['path'], req_ref['sha256'],
        branch, stage, str(output)]
    if insertion: argv += [insertion['path'], insertion['sha256']]
    return argv


def verify_insertion(req_ref, branch, seal_ref):
    req = json.loads(checked(req_ref).read_text())
    seal = json.loads(checked(seal_ref).read_text())
    if (seal.get('status') != 'COMPLETED_INSERTION_ONLY' or seal.get('request') != req_ref
        or seal.get('branch') != branch or seal.get('stage') != 'insert'):
        raise ValueError('completed authenticated insertion stage required')
    process = seal['process']
    if (process.get('exitCode') != 0 or process.get('groupAbsent') is not True
        or process.get('liveMembers') != []):
        raise ValueError('insertion native completion/cleanup unavailable')
    result = json.loads(checked(seal['result']).read_text())
    work = Path(seal['result']['path']).parent
    if process.get('argv') != stage_argv(req, req_ref, branch, 'insert', work):
        raise ValueError('insertion invocation differs')
    if (result.get('status') != 'COMPLETED_INSERTION_ONLY' or result.get('request') != req_ref
        or result.get('branch') != branch or result.get('policyDigest') != req['policyDigest']
        or result.get('legalPlacement') is not False or result.get('eligibleForPpa') is not False):
        raise ValueError('insertion result identity/scope differs')
    for key in ('checkpoint','before','after'): checked(result[key])
    if seal.get('checkpoint') != result['checkpoint'] or seal.get('nativeLog') is None:
        raise ValueError('insertion checkpoint/log binding differs')
    if checked(seal['nativeLog']).read_text().count('ACG_REPAIR_INSERTION_SERIALIZED') != 1:
        raise ValueError('insertion completion marker differs')
    return result


def native(req_ref, branch, stage, output, insertion=None):
    from openroad import Tech, Design
    import odb
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    import tap_scoped_activity_v1 as activity
    from physical_bringup_placement import geometry, audit_geometry
    req = json.loads(checked(req_ref).read_text()); original = recheck(req,deep=False)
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
    command(insertion_commands(checked(b['library']).read_text(),b['allowedMasters']),'repair-design')
    command('write_sdc '+cts.quote(out/'actual-constraints.sdc'),'constraints-export')
    constraint_readback=constraints_readback((out/'actual-constraints.sdc').read_text())
    (out/'constraints-readback.json').write_text(json.dumps(constraint_readback,indent=2)+'\n')
    after = base.snapshot(block)
    (out/'after.json').write_text(json.dumps(after,indent=2)+'\n')
    preserve_original_pg(before,after)
    capacity=capacity_record(block,before,after)
    (out/'capacity.json').write_text(json.dumps(capacity,indent=2)+'\n')
    topology=base.audit_topology(before,after,buffer,b['roles']['cts_buffer'][1],set(b['allowedMasters'])) if stage == 'insert' else placement_identity(before,after)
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


def verify_lease(req_ref,lease_ref,output,affinity):
    lease=json.loads(checked(lease_ref).read_text())
    wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v4',
        plan=req_ref,planSha256=req_ref['sha256'],output=str(Path(output).resolve()),threads=1,
        serialCalls=2,nativeSecondsPerCall=[180,180],cleanupSecondsPerCall=3,
        wallSeconds=600,maxSeconds=600,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()):
        raise ValueError('scheduler task/plan/output/stage bounds differ')
    if type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:
        raise ValueError('actual singleton affinity differs')
    return lease


def validate_stage(req,req_ref,branch,stage,work,text,actual):
    expected='COMPLETED_INSERTION_ONLY' if stage=='insert' else 'SCOPED_STRUCTURAL_REPAIR'
    marker='ACG_REPAIR_INSERTION_SERIALIZED' if stage=='insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED'
    if (actual.get('schemaVersion')!=SCHEMA or actual.get('status')!=expected
        or actual.get('request')!=req_ref or actual.get('branch')!=branch or actual.get('stage')!=stage
        or actual.get('policyDigest')!=req['policyDigest'] or text.count(marker)!=1
        or actual.get('activity')!=POLICY['activity'] or actual.get('power')!=POLICY['power']
        or actual.get('eligibleForFlow') is not False or actual.get('eligibleForPpa') is not False
        or actual.get('legalPlacement') is not (stage=='place')):
        raise ValueError('actual stage completion/identity/scope differs')
    for key in ('checkpoint','before','after','capacityReport','constraintExport','constraintReadback'): checked(actual[key])
    if (actual['constraints']!=constraints_readback(checked(actual['constraintExport']).read_text())
        or actual['constraints']!=json.loads(checked(actual['constraintReadback']).read_text())
        or actual['capacity']!=json.loads(checked(actual['capacityReport']).read_text())):
        raise ValueError('actual capacity/constraint readback differs')
    if actual['checkpoint']['path']!=str(work/('repair-design.odb' if stage=='insert' else 'repaired.odb')):
        raise ValueError('stage checkpoint path differs')
    return expected


def execute(req_ref,lease_ref,output):
    import os
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    started=time.monotonic();req=json.loads(checked(req_ref).read_text())
    recheck(req);preflight=time.monotonic()-started
    verify_lease(req_ref,lease_ref,output,os.sched_getaffinity(0))
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    result=dict(schemaVersion=SCHEMA,status='FAILED',request=req_ref,lease=lease_ref,branches={},
        activity=POLICY['activity'],power=POLICY['power'],preflightSeconds=preflight,
        eligibleForFlow=False,eligibleForPpa=False,legalPlacement=False,
        scope='matched insertion-only experiment; actual capacity observation; no placement')
    try:
        for branch in ('reference','treatment'):
            check_start=time.monotonic();recheck(req,deep=False)
            remaining=597-(time.monotonic()-started)
            if remaining<=3:raise TimeoutError('overall insertion experiment deadline exhausted')
            work=out/(branch+'-insert');log=out/(branch+'-insert.log')
            item=dict(status='FAILED',process={},directPreflightSeconds=time.monotonic()-check_start)
            result['branches'][branch]=item
            cts.run_native(stage_argv(req,req_ref,branch,'insert',work),log,min(180,remaining-3),item['process'])
            actual=json.loads((work/'result.json').read_text());text=log.read_text()
            expected=validate_stage(req,req_ref,branch,'insert',work,text,actual)
            if actual.get('sourceCheckpoint')!=json.loads(checked(req['effectiveRequest']).read_text())['branches'][branch]['placedCheckpoint']:
                raise ValueError('fresh original pre-insertion checkpoint required')
            item.update(status=expected,request=req_ref,branch=branch,stage='insert',
                result=ref(work/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log),
                capacity=actual['capacity'],capacityReport=actual['capacityReport'],
                constraints=actual['constraints'],constraintExport=actual['constraintExport'],
                constraintReadback=actual['constraintReadback'],
                activity=POLICY['activity'],power=POLICY['power'],commandUnitsReadback=units.verify(text))
            checked(req_ref);checked(lease_ref);recheck(req,deep=False)
            seal=out/(branch+'-insert-receipt.json');seal.write_text(json.dumps(item,indent=2,allow_nan=False)+'\n')
            item['seal']=ref(seal);verify_insertion(req_ref,branch,ref(seal))
        units.compare(result['branches']['reference']['commandUnitsReadback']['finalWireRcSi'],
            result['branches']['treatment']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_INSERTION_ONLY_EXPERIMENT'
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error);raise
    finally:
        post_started=time.monotonic()
        try:checked(req_ref);checked(lease_ref);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['postflightSeconds']=time.monotonic()-post_started
        result['elapsedSeconds']=time.monotonic()-started
        if result['elapsedSeconds']>600:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]
        (out/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status']!='PAIRED_INSERTION_ONLY_EXPERIMENT':raise RuntimeError('insertion experiment integrity/deadline failed')
    return result


if __name__=='__main__':
    import sys
    action,path,sha,*rest=sys.argv[1:];item=dict(path=path,sha256=sha)
    if action=='check' and not rest:recheck(json.loads(checked(item).read_text()));print('READY_NO_NATIVE')
    elif action=='native' and len(rest) in (3,5):
        branch,stage,output,*seal=rest
        native(item,branch,stage,output,dict(path=seal[0],sha256=seal[1]) if seal else None)
    elif action=='execute' and len(rest)==3:execute(item,dict(path=rest[0],sha256=rest[1]),rest[2])
    else:raise ValueError('invalid action/argument inventory')
