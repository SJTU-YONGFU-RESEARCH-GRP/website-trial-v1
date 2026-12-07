"""Additive split insertion -> full warm-start GPL -> DPL structural repair.
Frozen v1 inputs, models and failures remain immutable. No timing/PPA admission.
"""
import copy
import json
import time
from pathlib import Path
import common_prects_data_repair_v1 as base
import tap_reserved_cts_v4 as placement
import repair_timing_model_binding_v1 as model_binding
import repair_model_parse_receipt_v1 as parser_receipt
from physical_bringup_placement import placement_density

ref, checked, digest = base.ref, base.checked, base.digest
SCHEMA = 'acg.common-prects-data-repair.v2'
BOUNDS = dict(insertionNativeSeconds=120, placementNativeSeconds=900,
    cleanupSecondsPerCall=3, serialCalls=4, wallSeconds=2400, threads=1, noRetry=True)
POLICY = dict(base.POLICY, schemaVersion=SCHEMA,
    legalization=copy.deepcopy(placement.PLACEMENT_POLICY),
    stageOrder=['repair-design', 'full-warmstart-gpl', 'diamond-dpl'],
    insertionCheckpoint='write/reopen/audit/seal before placement',
    globalCheckpoint='write/reopen/audit before DPL; unlegalized diagnostic only')
ROOT = Path('/home/duhaochen/OpenROAD-flow-scripts/tools/OpenROAD')
EVIDENCE = ['src/gpl/src/replace.tcl', 'src/gpl/src/replace.cpp',
    'src/rsz/src/Resizer.cc', 'src/gpl/README.md']
HEAD = '7cfb2105c93c35ce73de9cf4f538de1c9bf8115a'
BANNER = 'OpenROAD 26Q3-771-g7cfb2105c9'


def prepare(base_ref, parser_ref, prior_failure, output):
    original, failed_request = model_binding.verify(base_ref)
    parser_receipt.verify(parser_ref,base_ref)
    parser = json.loads(checked(parser_ref).read_text())
    if parser.get('status') != 'RETAINED_MERGED_MODEL_PARSE_VERIFIED':
        raise ValueError('verified retained model parser required')
    failed = json.loads(checked(prior_failure).read_text())
    if failed.get('request') != failed_request or failed.get('status') != 'FAILED' or failed.get('inputsUnchanged') is not True:
        raise ValueError('prior failure provenance differs')
    req = dict(schemaVersion=SCHEMA, status='PREPARED_SCOPED_STRUCTURAL_REPAIR',
        baseRequest=base_ref, failedRequest=failed_request, openroad=original['openroad'], modelParse=parser_ref, priorFailure=prior_failure,
        policy=POLICY, policyDigest=digest(POLICY), bounds=BOUNDS, source=ref(__file__),
        sources=closure(), sourceEvidence=[ref(ROOT/x) for x in EVIDENCE],
        installedSourceObservation=dict(sourceGitHead=HEAD, installedBanner=BANNER,
            bannerLog=ref(Path(prior_failure['path']).parent/'reference.log'),
            prefixMatches=True, reproducibleBuildProven=False),
        eligibleForFlow=False, eligibleForPpa=False)
    path = Path(output); path.parent.mkdir(parents=True, exist_ok=False)
    path.write_text(json.dumps(req, indent=2)+'\n')
    return ref(path)


def closure():
    paths = {x['path'] for x in base.helper_sources()}
    paths.update([str(Path(base.__file__).resolve()), str(Path(placement.__file__).resolve()), str(Path(model_binding.__file__).resolve()), str(Path(parser_receipt.__file__).resolve()), str(Path(parser_receipt.runner.__file__).resolve()), str(Path(parser_receipt.parser.__file__).resolve())])
    return [ref(p) for p in sorted(paths)]


def recheck(req):
    from measured_characterization_v1 import references
    if (req.get('schemaVersion') != SCHEMA or req.get('policy') != POLICY
        or req.get('policyDigest') != digest(POLICY) or req.get('bounds') != BOUNDS
        or req.get('source') != ref(__file__) or req.get('sources') != closure()
        or req.get('status') != 'PREPARED_SCOPED_STRUCTURAL_REPAIR'
        or req.get('eligibleForFlow') is not False or req.get('eligibleForPpa') is not False):
        raise ValueError('split repair source/policy/bounds differ')
    for item in references(req): checked(item)
    original, failed_request = model_binding.verify(req['baseRequest'])
    if req.get('openroad') != original['openroad']: raise ValueError('installed runtime differs')
    if req.get('failedRequest') != failed_request: raise ValueError('original failed request differs')
    if req['sourceEvidence'] != [ref(ROOT/x) for x in EVIDENCE]:
        raise ValueError('placement source evidence differs')
    obs = req['installedSourceObservation']
    if (obs.get('sourceGitHead') != HEAD or obs.get('installedBanner') != BANNER
        or obs.get('prefixMatches') is not True or obs.get('reproducibleBuildProven') is not False
        or BANNER not in checked(obs['bannerLog']).read_text()):
        raise ValueError('installed/source version observation differs')
    validate_evidence_bindings(req, original)
    return original


def validate_evidence_bindings(req, original):
    parser_receipt.verify(req['modelParse'],req['baseRequest'])
    parser=json.loads(checked(req['modelParse']).read_text())
    plan=json.loads(checked(parser['plan']).read_text())
    if (parser.get('status')!='RETAINED_MERGED_MODEL_PARSE_VERIFIED'
        or plan.get('library')!=original['modelBinding']['library']
        or plan.get('descriptor')!=original['modelBinding']['descriptor']
        or plan.get('openroad')!=original['openroad']):
        raise ValueError('retained parser model/runtime binding differs')
    failed=json.loads(checked(req['priorFailure']).read_text())
    if (failed.get('request')!=req['failedRequest'] or failed.get('status')!='FAILED'
        or failed.get('inputsUnchanged') is not True):
        raise ValueError('prior failure provenance differs')


def insertion_commands(liberty, allowed):
    from cts_checkpoint_v2 import candidate_whitelist_tcl
    return '\n'.join([candidate_whitelist_tcl(liberty, allowed),
        'set_max_transition 0.1 [current_design]', 'set_max_capacitance 0.04 [current_design]',
        'set_max_fanout 20 [current_design]', 'estimate_parasitics -placement',
        'repair_design -verbose'])+'\n'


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
    req = json.loads(checked(req_ref).read_text()); original = recheck(req)
    if branch not in ('reference','treatment') or stage not in ('insert','place'):
        raise ValueError('unknown branch/stage')
    b = original['branches'][branch]
    prior = verify_insertion(req_ref,branch,insertion) if stage == 'place' else None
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
    density_record = None
    if stage == 'insert':
        command(insertion_commands(checked(b['library']).read_text(),b['allowedMasters']),'repair-design')
    else:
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
    topology=base.audit_topology(before,after,buffer,b['roles']['cts_buffer'][1],set(b['allowedMasters'])) if stage == 'insert' else placement_identity(before,after)
    if reservation['plan'] is not None: taps.audit_reservation(block,reservation['plan'])
    tcl.evaluate(design,cts.inventory_tcl(spec),out/'after-master-evaluation.json')
    geometry_result = audit_geometry(*geometry(block)) if stage == 'place' else None
    # Serialization happens before optional reporting; insertion is never called legal.
    checkpoint_ref=checkpoint('repair-design' if stage == 'insert' else 'repaired',after)
    tcl.evaluate(design,activity.hook(b['scopedReport'],reservation),out/'activity-evaluation.json')
    tcl.evaluate(design,units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),out/'final-units-evaluation.json')
    result=dict(schemaVersion=SCHEMA,status='COMPLETED_INSERTION_ONLY' if stage == 'insert' else 'SCOPED_STRUCTURAL_REPAIR',
        branch=branch,stage=stage,request=req_ref,policyDigest=req['policyDigest'],
        sourceCheckpoint=prior['checkpoint'] if prior else b['placedCheckpoint'],insertionSeal=insertion,
        checkpoint=checkpoint_ref,before=ref(out/'before.json'),after=ref(out/'after.json'),
        topology=topology,finalGeometry=geometry_result,density=density_record,
        legalPlacement=stage=='place',eligibleForFlow=False,eligibleForPpa=False)
    if stage == 'place':
        design.writeDef(str(out/'repaired.def'))
        command('write_verilog '+cts.quote(out/'repaired.v'),'verilog')
        command('set ::env(ACG_CTS_OBSERVATION) '+cts.quote(out/'pins.tsv')+'\nsource '+cts.quote(checked(original['observer'])),'observe')
        result.update(physicalDef=ref(out/'repaired.def'),mappedVerilog=ref(out/'repaired.v'),observation=ref(out/'pins.tsv'))
    (out/'result.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print('ACG_REPAIR_INSERTION_SERIALIZED' if stage == 'insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED',flush=True)
    return result


def verify_lease(req_ref, lease_ref, output, affinity):
    lease=json.loads(checked(lease_ref).read_text())
    wanted=dict(schemaVersion='acg.scheduler.allocation.v1',task='common-prects-data-repair-v2',
        plan=req_ref,planSha256=req_ref['sha256'],output=str(Path(output).resolve()),
        threads=1,serialCalls=4,nativeSecondsPerCall=[120,900,120,900],
        cleanupSecondsPerCall=3,wallSeconds=2400,maxSeconds=2400,noRetry=True)
    if any(type(lease.get(k)) is not type(v) or lease.get(k)!=v for k,v in wanted.items()):
        raise ValueError('scheduler task/plan/output/stage bounds differ')
    if type(lease.get('cpu')) is not int or set(affinity)!={lease['cpu']}:
        raise ValueError('actual singleton affinity differs')
    return lease


def execute(req_ref, lease_ref, output):
    import os
    import cts_checkpoint_v2 as cts
    import common_eda_units_v1 as units
    import scoped_async_runtime_v1 as scoped
    import tap_scoped_activity_v1 as activity
    started=time.monotonic()
    req=json.loads(checked(req_ref).read_text()); original=recheck(req)
    verify_lease(req_ref,lease_ref,output,os.sched_getaffinity(0))
    out=Path(output);out.mkdir(parents=True,exist_ok=False)
    result=dict(status='FAILED',request=req_ref,lease=lease_ref,branches={},
        eligibleForFlow=False,eligibleForPpa=False,scope='split structural repair; fresh CTS and final domain still required')
    try:
        for branch in ('reference','treatment'):
            entry=dict(status='FAILED',stages={});result['branches'][branch]=entry
            seal_ref=None
            for stage,limit in [('insert',120),('place',900)]:
                recheck(req)
                remaining=2397-(time.monotonic()-started)
                if remaining<=3: raise TimeoutError('overall repair deadline exhausted')
                work=out/(branch+'-'+stage);log=out/(branch+'-'+stage+'.log')
                item=dict(status='FAILED',process={});entry['stages'][stage]=item
                argv=stage_argv(req,req_ref,branch,stage,work,seal_ref)
                cts.run_native(argv,log,min(limit,remaining-3),item['process'])
                actual=json.loads((work/'result.json').read_text());text=log.read_text()
                expected='COMPLETED_INSERTION_ONLY' if stage=='insert' else 'SCOPED_STRUCTURAL_REPAIR'
                marker='ACG_REPAIR_INSERTION_SERIALIZED' if stage=='insert' else 'ACG_SCOPED_STRUCTURAL_REPAIR_SERIALIZED'
                if (actual.get('status')!=expected or actual.get('request')!=req_ref
                    or actual.get('branch')!=branch or actual.get('stage')!=stage
                    or actual.get('policyDigest')!=req['policyDigest'] or text.count(marker)!=1):
                    raise ValueError('actual stage completion/identity differs')
                reserved=json.loads(checked(original['branches'][branch]['reservation']).read_text())
                item.update(status=expected,request=req_ref,branch=branch,stage=stage,
                    result=ref(work/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log),
                    commandUnitsReadback=units.verify(text),
                    scopedReadback=scoped.readback(text,original['branches'][branch]['scopedReport']),
                    reservedTapScopeReadback=activity.verify(text,reserved))
                # Seal a completed stage immediately, not in the final paired receipt.
                checked(req_ref);checked(lease_ref);recheck(req)
                seal=out/(branch+'-'+stage+'-receipt.json')
                seal.write_text(json.dumps(item,indent=2,allow_nan=False)+'\n')
                item['seal']=ref(seal)
                if stage=='insert': seal_ref=ref(seal);verify_insertion(req_ref,branch,seal_ref)
            entry.update(status='SCOPED_STRUCTURAL_REPAIR',result=entry['stages']['place']['result'],
                checkpoint=entry['stages']['place']['checkpoint'])
        units.compare(result['branches']['reference']['stages']['place']['commandUnitsReadback']['finalWireRcSi'],
            result['branches']['treatment']['stages']['place']['commandUnitsReadback']['finalWireRcSi'])
        result['status']='PAIRED_SCOPED_STRUCTURAL_REPAIR'
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error)
        raise
    finally:
        try:
            checked(req_ref);checked(lease_ref);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:
            result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-started
        if result['elapsedSeconds']>BOUNDS['wallSeconds']:result.update(status='FAILED',deadlineExceeded=True)
        result['retainedFiles']=[ref(p) for p in sorted(out.rglob('*')) if p.is_file()]
        (out/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    if result['status']!='PAIRED_SCOPED_STRUCTURAL_REPAIR':raise RuntimeError('repair integrity/deadline failed')
    return result


if __name__=='__main__':
    import sys
    action,path,sha,*rest=sys.argv[1:]; item=dict(path=path,sha256=sha)
    if action=='check' and not rest:recheck(json.loads(checked(item).read_text()));print('READY_NO_NATIVE')
    elif action=='native' and len(rest) in (3,5):
        branch,stage,output,*seal=rest
        native(item,branch,stage,output,dict(path=seal[0],sha256=seal[1]) if seal else None)
    elif action=='execute' and len(rest)==3:execute(item,dict(path=rest[0],sha256=rest[1]),rest[2])
    else:raise ValueError('invalid action/argument inventory')
