"""Current-run paired detailed route; no registration or execution authority.

The predecessor is verified by fresh_global_route_v1, never a historical route.
Saved access points are checked after restore and PRE hook, before routing.
"""
import importlib, json, math, os, re, signal, subprocess, tempfile, time
from pathlib import Path
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as closure_helper
import physical_route_compile_v4 as compiler
import physical_continuation_replay_sdc_v3 as sdc
import common_eda_units_v1 as units
import saved_ap_detail_guard_v1 as ap
import checked_tcl_eval_v1 as tcl
import fresh_global_route_v1 as global_route

SCHEMA='acg.fresh-detail-route.v1'
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[1200,1200],cleanupSecondsPerCall=3,wallSeconds=2700,threads=1,noRetry=True)
FIXED=dict(global_route.FIXED,SKIP_DETAILED_ROUTE='0')
BRANCH_FIELDS=global_route.BRANCH_FIELDS
HERE=Path(__file__).resolve().parent
ref,checked,read=proof.reference,proof.checked,proof.read


def validate_environment(env):
    global_route.validate_environment(env)
    if any(env.get(k)!=v for k,v in FIXED.items()):raise ValueError('detail route policy differs')
    if env.get('DETAILED_ROUTE_ARGS')!='':raise ValueError('unreviewed detailed route arguments')
    if env.get('REPAIR_PDN_VIA_LAYER',''):raise ValueError('PDN via repair is not authorized')
    if any(env.get(k,'') for k in ('PRE_DETAIL_ROUTE_TCL','POST_DETAIL_ROUTE_TCL')):raise ValueError('unreviewed detail route hook')
    if env.get('SKIP_ANTENNA_REPAIR_POST_DRT')!='1':raise ValueError('antenna repair must be disabled')
    return env


def validate_pinned_kernel(source, metadata):
    # KEEP_VARS=0 means route erasure must preserve every policy control.
    if [line.strip() for line in source.splitlines()].count('erase_non_stage_variables route') != 1:
        raise ValueError('unexpected route environment erasure')
    if source.count('append_env_var additional_args OR_SEED -or_seed 1') != 1:
        raise ValueError('unexpected pinned seed mechanism')
    for key in ('OR_SEED','SKIP_DETAILED_ROUTE','SKIP_ANTENNA_REPAIR_POST_DRT','DETAILED_ROUTE_ARGS'):
        if 'route' not in metadata.get(key,{}).get('stages',[]):
            raise ValueError('route policy variable erased: '+key)
    return True


def compile_detail(checkpoint,source,restore,output,*,additional_lefs,liberty,buffer):
    result=compiler.prepare(checkpoint,source,restore,'detail',output,additional_lefs=additional_lefs,liberty=liberty,buffer=buffer)
    action=checked(result['action']).read_text()
    # The original kernel must have exactly the restore/PRE/router order required
    # by the installed saved-access-point guard.
    ap.split_action(action)
    if action.count('append_env_var additional_args OR_SEED -or_seed 1')!=1:
        raise ValueError('unexpected pinned ORFS seed mechanism')
    return result


def closure():
    roots=[Path(__file__),HERE/'fresh_global_route_v1.py']
    return [dict(path=p,sha256=h) for p,h in sorted(closure_helper.closure(roots).items())]


def derived(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    previous=flow.predecessor(intent['run'],'detail-route')
    if previous is None or intent!=flow.identity(intent['run'],'detail-route',previous) or checked(stage_input)!=flow.stage_path(root,'detail-route')/'stage-input.json':raise ValueError('current-run detail intent differs')
    prior=flow.verify_stage(intent['run'],'global-route')
    if prior!=read(previous):raise ValueError('global predecessor differs')
    q=read(prior['producerRequest']);pair=global_route.verify(q['stageInput'],prior['producerReceipt'])
    if pair.get('status')!='AUTHENTICATED_FRESH_GLOBAL_ROUTE_PAIR' or pair.get('eligibleForFlow') is not False or pair.get('eligibleForPpa') is not False:raise ValueError('fresh paired global route required')
    effective=pair['effective'];native=flow.stage_path(root,'detail-route')/'native';branches={};envs={}
    policies=recipe['common'].get('nativeAccessPolicies',{})
    if policies:
        import staged_router_access_v1 as access
        if set(access.applicable_policies(policies,effective['branches']['treatment']['lef'],checked)) != set(policies):
            raise ValueError('candidate native access macro differs from treatment LEF')
    for b in proof.BRANCHES:
        item=pair['branches'][b]
        for k in ('checkpoint','guide','sdc','physical','specialWires','result','nativeLog'):proof.owned(item[k],flow.stage_path(root,'global-route')/'native')
        checked(item['reservation']);branches[b]={k:item[k] for k in ('checkpoint','guide','sdc','physical','specialWires','reservation')}
        env=dict(pair['environment'][b]);env.update(RESULTS_DIR=str(native/b/'results'),REPORTS_DIR=str(native/b/'reports'),SKIP_DETAILED_ROUTE='0',DETAILED_ROUTE_ARGS='')
        validate_environment(env);envs[b]=env
    global_route.compare_environments(*[envs[b] for b in proof.BRANCHES])
    return dict(schemaVersion=SCHEMA,stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=previous,globalRequest=pair['request'],globalReceipt=pair['receipt'],effective=effective,common=pair['common'],nativeAccessPolicies=recipe['common'].get('nativeAccessPolicies',{}),branches=branches,environment=envs,scripts=pair['scripts'],platform=pair['platform'],source=ref(__file__),sources=closure(),nativeRoot=str(native),bounds=BOUNDS,eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    q=derived(stage_input)
    if Path(output)!=Path(q['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('detail prepared path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,q);return ref(output)


def recheck(r):
    q=read(r)
    if q!=derived(q['stageInput']):raise ValueError('detail predecessor, closure or policy changed')
    return q


def action_for(q,b):
    from cts_checkpoint_v2 import quote
    import fresh_repaired_area_placement_v1 as placement
    source=checked(ref(global_route.SCRIPTS/'detail_route.tcl')).read_text()
    marker='load_design 5_1_grt.odb 5_1_grt.sdc'
    if source.splitlines().count(marker)!=1 or source.splitlines().count('source $::env(SCRIPTS_DIR)/load.tcl')!=1:raise ValueError('unexpected pinned detail source')
    item=q['branches'][b];branch=q['effective']['branches'][b]
    buffer=branch['roles']['cts_buffer'][0]
    replacement=('read_db '+quote(checked(item['checkpoint']))+'\nread_liberty '+quote(checked(branch['library']))+'\n'+placement.base.render_restore(q['effective'],b)+'\nset acg_route_buf [get_lib_cells '+quote(buffer)+']\nif {[llength $acg_route_buf] != 1 || ![get_property $acg_route_buf is_buffer] || [get_property $acg_route_buf dont_use]} {error \"selected route buffer is unavailable\"}\nputs \"ACG_ROUTE_BUFFER_READY [get_property $acg_route_buf is_buffer] [get_property $acg_route_buf dont_use]\"')
    action=source.replace(marker,replacement,1)+'\n'+units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL')+'\n'
    ap.split_action(action)
    metadata=json.loads(checked(ref(global_route.SCRIPTS/'variables.json')).read_text())
    validate_pinned_kernel(source,metadata)
    return action


def native_argv(q,r,b,out):
    return [q['effective']['openroad']['path'],'-no_init','-exit','-threads','1','-python',q['source']['path'],'native',r['path'],r['sha256'],b,str(out)]


def exec_filtered(q,r,b,out,prepared,original):
    handoff=dict(request=r,branch=b,original=original,
                 checkpoint=ref(prepared['checkpoint']),annotatedCheckpoint=ref(prepared['annotatedCheckpoint']),report=ref(prepared['report']),
                 annotatedLef=ref(prepared['annotatedLef']),masters=prepared['masters'])
    flow.write_new(out/'native-access-handoff.json',handoff)
    binary=q['effective']['openroad']['path']
    os.execv(binary,[binary,'-no_init','-exit','-threads','1','-python',q['source']['path'],
                     'native-filtered',r['path'],r['sha256'],b,str(out)])
    raise RuntimeError('OpenROAD exec unexpectedly returned')


def native(r,b,output,filtered=False):
    from openroad import Tech,Design
    import odb
    import tap_reservation_v2 as taps
    import fresh_post_cts_pg_v1 as pg
    import fresh_repaired_area_placement_v1 as placement
    q=recheck(r);out=Path(output)
    if b not in proof.BRANCHES or out!=Path(q['nativeRoot'])/b:raise ValueError('detail branch/output differs')
    if {k:os.environ.get(k) for k in q['environment'][b]}!=q['environment'][b]:raise ValueError('detail native environment differs')
    item=q['branches'][b];branch=q['effective']['branches'][b]
    if not filtered:
        out.mkdir(exist_ok=False);(out/'results').mkdir();(out/'reports').mkdir()
        if q['nativeAccessPolicies']:
            import staged_router_access_v1 as access
            db=odb.dbDatabase.create();odb.read_db(db,str(checked(item['checkpoint'])))
            applicable=access.applicable_policies(q['nativeAccessPolicies'],branch['lef'],checked)
            prepared=access.prepare(odb,db,applicable,branch['lef'],out/'native-access',checked)
            if prepared is not None:
                # exec replaces this interpreter, retaining the managed PID and deadline.
                exec_filtered(q,r,b,out,prepared,item['checkpoint'])
    else:
        handoff=read(ref(out/'native-access-handoff.json'))
        if handoff.get('request')!=r or handoff.get('branch')!=b or handoff.get('original')!=item['checkpoint']:
            raise ValueError('native-access handoff identity differs')
        for key,name in (('checkpoint','filtered.odb'),('annotatedCheckpoint','annotated.odb'),('report','filter-report.json'),('annotatedLef','annotated.lef')):
            if handoff.get(key)!=ref(out/'native-access'/name):raise ValueError('native-access handoff artifact differs')
        report=read(handoff['report'])
        if report.get('mode')!='treatment' or report.get('inputSha256')!=handoff['annotatedCheckpoint']['sha256'] or report.get('outputSha256')!=handoff['checkpoint']['sha256']:
            raise ValueError('native-access filter result differs')
        item=dict(item,checkpoint=handoff['checkpoint'])
    tech0=Tech();d0=Design(tech0);d0.readDb(str(checked(item['checkpoint'])));block=d0.getBlock()
    before=placement.base.snapshot(block);physical=pg.inventory(block,tech0.getDB().getTech(),branch['masterSpec'])
    if physical!=read(item['physical']):raise ValueError('global route physical inventory differs')
    special=global_route.special_wire_geometry(block)
    if special!=read(item['specialWires']):raise ValueError('global route special wire inventory differs')
    reservation=read(item['reservation'])
    if reservation['plan'] is not None:taps.audit_reservation(block,reservation['plan'])
    action=action_for(q,b)
    if filtered:
        from cts_checkpoint_v2 import quote
        original='read_db '+quote(checked(q['branches'][b]['checkpoint']))
        replacement='read_db '+quote(checked(item['checkpoint']))
        if action.count(original)!=1:raise ValueError('native-access checkpoint substitution differs')
        action=action.replace(original,replacement,1)
    (out/'action.tcl').write_text(action)
    tech=Tech();design=Design(tech)
    counts=ap.run(design,action,item['checkpoint'],out/'gate-before.odb',out/'gate-after.odb',tcl.evaluate,odb.write_db)
    from cts_checkpoint_v2 import quote
    tcl.evaluate(design,'write_def '+quote(out/'results'/'5_2_route.def')+'\nwrite_sdc '+quote(out/'results'/'5_2_route.sdc'))
    candidate=out/'results'/'5_2_route.odb';antenna=out/'reports'/'drt_antennas.log'
    if any(not (out/'results'/name).is_file() or (out/'results'/name).stat().st_size==0 for name in ('5_2_route.def','5_2_route.sdc')):raise ValueError('detail DEF or SDC missing')
    if not candidate.is_file() or not antenna.is_file() or not (out/'reports'/'5_route_drc.rpt').is_file():raise ValueError('detail route artifacts missing')
    db=odb.dbDatabase.create();odb.read_db(db,str(candidate));reopened=db.getChip().getBlock()
    after=placement.base.snapshot(reopened)
    if after!=before or pg.inventory(reopened,db.getTech(),branch['masterSpec'])!=physical or global_route.special_wire_geometry(reopened)!=special:raise ValueError('detail changed topology, PG or physical inventory')
    if reservation['plan'] is not None:taps.audit_reservation(reopened,reservation['plan'])
    flow.write_new(out/'before.json',before);flow.write_new(out/'after.json',after);flow.write_new(out/'physical.json',physical);flow.write_new(out/'special-wires.json',special)
    flow.write_new(out/'gate.json',dict(schema=ap.SCHEMA,checkpoint=item['checkpoint'],counts=counts,beforeSha256=ap.sha(out/'gate-before.odb'),afterSha256=ap.sha(out/'gate-after.odb'),eligibleForFlow=False))
    recheck(r)
    flow.write_new(out/'result.json',dict(schemaVersion=SCHEMA,status='DETAIL_ROUTE_DIAGNOSTIC_ONLY',request=r,branch=b,input=q['branches'][b]['checkpoint'],accessHandoff=ref(out/'native-access-handoff.json') if filtered else None,checkpoint=ref(candidate),routeDef=ref(out/'results'/'5_2_route.def'),sdc=ref(out/'results'/'5_2_route.sdc'),antennaReport=ref(antenna),drcReport=ref(out/'reports'/'5_route_drc.rpt'),action=ref(out/'action.tcl'),gate=ref(out/'gate.json'),before=ref(out/'before.json'),after=ref(out/'after.json'),physical=ref(out/'physical.json'),specialWires=ref(out/'special-wires.json'),eligibleForFlow=False,eligibleForPpa=False))


def verify_log(text):
    if 'ACG_ROUTE_BUFFER_READY 1 0' not in text:raise ValueError('selected detail route buffer check missing')
    if not re.search(r'(?m)^.*detailed_route\b[^\n]*\-or_seed\s+0(?:\s|$)',text):raise ValueError('detail route seed-zero command missing')
    return units.verify(text)


def validate_drc(report, log):
    # The pinned router emits an empty final report when there are no markers.
    # An empty file alone is not evidence that routing finished: require the
    # final iteration count and the router's ordered completion markers too.
    if not isinstance(report, bytes) or report != b'':
        raise ValueError('detail DRC report is nonempty or unrecognized')
    counts=list(re.finditer(r'(?m)^\[INFO DRT-0199\]\s+Number of violations = ([0-9]+)\.\s*$',log))
    if not counts or log.count('[INFO DRT-0199]')!=len(counts):
        raise ValueError('detail DRC iteration summary missing or malformed')
    markers=('[INFO DRT-0198] Complete detail routing.','[INFO DRT-0180] Post processing.','[INFO DRT-0501] Runtime:')
    if any(log.count(marker)!=1 for marker in markers):
        raise ValueError('detail DRC completion summary missing or ambiguous')
    positions=[log.index(marker) for marker in markers]
    if not (counts[-1].end()<positions[0]<positions[1]<positions[2]) or int(counts[-1].group(1))!=0:
        raise ValueError('detail DRC final count is nonzero or incomplete')
    if not re.search(r'(?m)^\[INFO DRT-0501\] Runtime: [0-9]+(?:\.[0-9]+)?s\s*$',log):
        raise ValueError('detail DRC runtime summary malformed')
    return 0


def lease_shape(r,out,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-detail-route-v1',request=r,outputDir=str(out),cpu=cpu,assignedCpu=cpu,threads=1,serialCalls=2,nativeSecondsPerCall=[1200,1200],cleanupSecondsPerCall=3,wallSeconds=2700,noRetry=True,libraryAdmission=False)


def validate_result(q,r,b,out,log):
    x=read(ref(out/'result.json'));source=q['branches'][b]
    if x.get('schemaVersion')!=SCHEMA or x.get('status')!='DETAIL_ROUTE_DIAGNOSTIC_ONLY' or x.get('request')!=r or x.get('branch')!=b or x.get('input')!=source['checkpoint'] or x.get('eligibleForFlow') is not False or x.get('eligibleForPpa') is not False:raise ValueError('detail result identity differs')
    for key,path in [('checkpoint','results/5_2_route.odb'),('routeDef','results/5_2_route.def'),('sdc','results/5_2_route.sdc'),('antennaReport','reports/drt_antennas.log'),('drcReport','reports/5_route_drc.rpt'),('action','action.tcl'),('gate','gate.json'),('before','before.json'),('after','after.json'),('physical','physical.json'),('specialWires','special-wires.json')]:
        if x.get(key)!=ref(out/path):raise ValueError('detail artifact differs: '+key)
    validate_drc(checked(x['drcReport']).read_bytes(),log)
    if read(x['before'])!=read(x['after']) or read(x['physical'])!=read(source['physical']) or read(x['specialWires'])!=read(source['specialWires']):raise ValueError('detail topology/physical readback differs')
    action=action_for(q,b);gate_checkpoint=source['checkpoint']
    if x.get('accessHandoff') is not None:
        if x['accessHandoff']!=ref(out/'native-access-handoff.json'):raise ValueError('access handoff ref differs')
        handoff=read(x['accessHandoff'])
        if handoff.get('request')!=r or handoff.get('branch')!=b or handoff.get('original')!=source['checkpoint'] or not handoff.get('masters') or not set(handoff['masters']).issubset(q['nativeAccessPolicies']):raise ValueError('access handoff binding differs')
        for key,name in (('checkpoint','filtered.odb'),('annotatedCheckpoint','annotated.odb'),('report','filter-report.json'),('annotatedLef','annotated.lef')):
            if handoff.get(key)!=ref(out/'native-access'/name):raise ValueError('access handoff artifact differs')
        report=read(handoff['report'])
        if report.get('mode')!='treatment' or report.get('inputSha256')!=handoff['annotatedCheckpoint']['sha256'] or report.get('outputSha256')!=handoff['checkpoint']['sha256'] or set(report.get('policies',{}))!=set(handoff['masters']):raise ValueError('access filter report differs')
        gate_checkpoint=handoff['checkpoint']
        from cts_checkpoint_v2 import quote
        old='read_db '+quote(checked(source['checkpoint']))
        if action.count(old)!=1:raise ValueError('access action differs')
        action=action.replace(old,'read_db '+quote(checked(gate_checkpoint)),1)
    if checked(x['action']).read_text()!=action:raise ValueError('detail action differs')
    gate=read(x['gate'])
    if gate.get('schema')!=ap.SCHEMA or gate.get('checkpoint')!=gate_checkpoint or gate.get('eligibleForFlow') is not False:raise ValueError('saved AP gate identity differs')
    if gate.get('beforeSha256')!=ap.sha(out/'gate-before.odb') or gate.get('afterSha256')!=ap.sha(out/'gate-after.odb') or gate['beforeSha256']!=gate['afterSha256']:raise ValueError('saved AP checkpoint changed')
    ap.validate(gate['counts']);return x


def execute(r,l,output):
    started=time.monotonic()
    q=recheck(r);lease=read(l);out=Path(output)
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,out,lease['cpu']) or os.sched_getaffinity(0)!={lease['cpu']} or str(out)!=q['nativeRoot']:raise ValueError('detail allocation/affinity/output differs')
    out.mkdir(exist_ok=False);records={};success=False;failure=None
    def cancel(signum,frame):
        if signum==signal.SIGALRM:raise TimeoutError('detail route external deadline')
        raise KeyboardInterrupt('detail route cancelled')
    saved={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM,signal.SIGALRM)}
    for s in saved:signal.signal(s,cancel)
    try:
        for b in proof.BRANCHES:
            checked(r);checked(l);recheck(r);work=out/b;log=out/(b+'.log');argv=native_argv(q,r,b,work);p=None;code=None;t0=time.monotonic();item={};records[b]=item
            try:
                with log.open('xb') as stream:
                    mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                    try:
                        p=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,env=q['environment'][b],start_new_session=True,preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,mask))
                        flow.write_new(out/(b+'-process.json'),dict(pid=p.pid,pgid=p.pid,argv=argv))
                    finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                    remaining=min(1200,2700-(time.monotonic()-started)-3)
                    if remaining<=0:raise TimeoutError('detail outer deadline exhausted')
                    code=p.wait(timeout=remaining)
            finally:
                mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                try:
                    if p is not None:
                        for sig in (signal.SIGTERM,signal.SIGKILL):
                            try:os.killpg(p.pid,sig)
                            except ProcessLookupError:pass
                            try:p.wait(timeout=1.4)
                            except subprocess.TimeoutExpired:pass
                        live=proof.live_group_members(p.pid)
                        item.update(process=dict(pid=p.pid,pgid=p.pid,argv=argv,exitCode=code,groupAbsent=not live,liveMembers=live,elapsedSeconds=time.monotonic()-t0),nativeLog=ref(log))
                        sidecar=out/(b+'-process.json')
                        if sidecar.is_file():item['processRef']=ref(sidecar)
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK,mask)
            if p is None or code!=0 or item['process']['groupAbsent'] is not True:raise RuntimeError('detail failed; no automatic retry or successor')
            log_text=checked(item['nativeLog']).read_text();validate_result(q,r,b,work,log_text);verify_log(log_text);item['result']=ref(work/'result.json')
        success=True
    except BaseException as exc:
        failure=dict(type=type(exc).__name__,message=str(exc));raise
    finally:
        for s,h in saved.items():signal.signal(s,h)
        unchanged=False
        try:checked(r);checked(l);recheck(r);unchanged=True
        finally:
            elapsed=time.monotonic()-started
            flow.write_new(out/'receipt.json',dict(schemaVersion=SCHEMA,status='PAIRED_DETAIL_ROUTE_DIAGNOSTIC' if success and unchanged and elapsed<=2700 else 'FAILED',request=r,lease=l,stageInput=q['stageInput'],runId=q['runId'],recipe=q['recipe'],commonLockSha256=q['commonLockSha256'],predecessor=q['predecessor'],branches=records,inputsUnchanged=unchanged,elapsedSeconds=elapsed,failure=failure,eligibleForFlow=False,eligibleForPpa=False))
    return ref(out/'receipt.json')


def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);r=receipt['request'];q=recheck(r);out=Path(q['nativeRoot'])
    if q['stageInput']!=stage_input or checked(receipt_ref)!=out/'receipt.json':raise ValueError('detail receipt ownership differs')
    if any(receipt.get(k)!=q[k] for k in ('stageInput','runId','recipe','commonLockSha256','predecessor')):raise ValueError('detail run identity differs')
    if receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='PAIRED_DETAIL_ROUTE_DIAGNOSTIC' or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False or set(receipt.get('branches',{}))!=set(proof.BRANCHES) or type(receipt.get('elapsedSeconds')) not in (int,float) or not math.isfinite(receipt['elapsedSeconds']) or not 0<=receipt['elapsedSeconds']<=2700:raise ValueError('completed paired detail required')
    lease=read(receipt['lease'])
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,out,lease['cpu']):raise ValueError('detail lease differs')
    branches={}
    for b in proof.BRANCHES:
        item=receipt['branches'][b];p=item['process'];work=out/b
        if item['nativeLog']!=ref(out/(b+'.log')) or item['result']!=ref(work/'result.json'):raise ValueError('detail process artifact differs')
        if item.get('processRef')!=ref(out/(b+'-process.json')) or read(item['processRef'])!=dict(pid=p.get('pid'),pgid=p.get('pgid'),argv=p.get('argv')):raise ValueError('detail process registration differs')
        if type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid'] or p.get('argv')!=native_argv(q,r,b,work) or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or proof.live_group_members(p['pgid']) or type(p.get('elapsedSeconds')) not in (int,float) or not math.isfinite(p['elapsedSeconds']) or not 0<=p['elapsedSeconds']<=1203:raise ValueError('detail process/cleanup differs')
        log_text=checked(item['nativeLog']).read_text();actual=validate_result(q,r,b,work,log_text);observation=verify_log(log_text)
        branches[b]=dict(checkpoint=actual['checkpoint'],routeDef=actual['routeDef'],sdc=actual['sdc'],antennaReport=actual['antennaReport'],drcReport=actual['drcReport'],physical=actual['physical'],specialWires=actual['specialWires'],reservation=q['branches'][b]['reservation'],gate=actual['gate'],accessHandoff=actual.get('accessHandoff'),result=item['result'],process=p,nativeLog=item['nativeLog'],commandUnitsReadback=observation)
    checked(r);checked(receipt_ref);checked(receipt['lease']);recheck(r)
    return dict(status='AUTHENTICATED_FRESH_DETAIL_ROUTE_PAIR',request=r,receipt=receipt_ref,stageInput=stage_input,effective=q['effective'],common=q['common'],environment=q['environment'],scripts=q['scripts'],platform=q['platform'],branches=branches,eligibleForFlow=False,eligibleForPpa=False)

if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:]
    if action not in ('native','native-filtered') or len(args)!=2:raise ValueError('native request/hash branch output required')
    native(dict(path=path,sha256=sha),*args,filtered=action=='native-filtered')
