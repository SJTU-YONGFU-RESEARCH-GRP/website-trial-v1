"""Fresh global-route preparation components. Execution is not yet registered.

This module deliberately rejects the historical seed-1 route lock. A caller
must bind a current-run PG predecessor and source closure before execution.
"""
import json
from pathlib import Path

SCHEMA = 'acg.fresh-global-route.v1'
FIXED = {'KEEP_VARS': '0', 'RECOVER_POWER': '0',
         'SKIP_INCREMENTAL_REPAIR': '1', 'OPT_POST_GRT_WNS': '0',
         'SKIP_ANTENNA_REPAIR': '1', 'SKIP_ANTENNA_REPAIR_POST_DRT': '1',
         'GENERATE_ARTIFACTS_ON_FAILURE': '0', 'GRT_SEED': '0', 'OR_SEED': '0',
         'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1',
         'MIN_ROUTING_LAYER':'met1', 'MAX_ROUTING_LAYER':'met5',
         'MIN_CLK_ROUTING_LAYER':'met3'}
BRANCH_FIELDS = frozenset(('RESULTS_DIR','REPORTS_DIR','LIB_FILES','SC_LEF',
                           'LIBERTY_FILE','LEF_FILE'))
MARKER = 'load_design 4_cts.odb 4_cts.sdc'


def validate_environment(env):
    if not isinstance(env, dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in env.items()):
        raise ValueError('environment must contain string values')
    if any(env.get(k) != v for k,v in FIXED.items()):
        raise ValueError('fresh common routing policy differs')
    for key in ('SCRIPTS_DIR','PLATFORM_DIR','RESULTS_DIR','REPORTS_DIR','LIB_FILES','SC_LEF'):
        if not Path(env.get(key,'')).is_absolute(): raise ValueError('absolute path required: '+key)
    if env.get('GLOBAL_ROUTE_ARGS') != '': raise ValueError('unreviewed route arguments')
    return env


def compare_environments(a,b):
    validate_environment(a); validate_environment(b)
    if {k:v for k,v in a.items() if k not in BRANCH_FIELDS} != {k:v for k,v in b.items() if k not in BRANCH_FIELDS}:
        raise ValueError('paired routing settings differ')


def compile_action(original, replacement, final_checks):
    """Replace only the legacy loader, preserving the pinned ORFS route body."""
    if original.splitlines().count(MARKER) != 1:
        raise ValueError('unexpected ORFS loader')
    if original.splitlines().count('source $::env(SCRIPTS_DIR)/load.tcl') != 1:
        raise ValueError('unexpected ORFS source')
    if not isinstance(replacement,str) or not replacement.strip() or not isinstance(final_checks,str) or not final_checks.strip():
        raise ValueError('fresh restore and readback required')
    return original.replace(MARKER,replacement,1)+'\n'+final_checks+'\n'

# Runtime adapter follows the current-run paired barrier, not the historical
# route runner's replay ancestry. This first draft is intentionally unregistered.
import importlib, math, os, signal, subprocess, time
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as source_closure
import fresh_post_cts_pg_v1 as pg
import fresh_repaired_area_placement_v1 as placement
import common_eda_units_v1 as units
from checked_tcl_eval_v1 import evaluate as tcl
from cts_checkpoint_v2 import quote

ref,read,checked=proof.reference,proof.read,proof.checked
HERE=Path(__file__).resolve().parent
ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow')
SCRIPTS=ROOT/'scripts'; PLATFORM=ROOT/'platforms/sky130hd'; DESIGN=ROOT/'designs/sky130hd/ibex'
CAP=1200
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[CAP,CAP],cleanupSecondsPerCall=4,wallSeconds=2700,threads=1,noRetry=True)


def tree_refs(root):
    if not root.is_dir() or any(p.is_symlink() for p in root.rglob('*')): raise ValueError('invalid source tree')
    return [ref(p) for p in sorted(root.rglob('*')) if p.is_file()]


def closure():
    return [dict(path=p,sha256=h) for p,h in sorted(source_closure.closure([Path(__file__),HERE/'fresh_post_cts_pg_v1.py']).items())]


def environment(branch, output):
    metadata=json.loads((SCRIPTS/'variables.json').read_text())
    env={k:str(v['default']) for k,v in metadata.items() if 'default' in v and isinstance(v['default'],(str,int,float)) and set(v.get('stages',[])) & {'All stages','grt','route'}}
    env.update(FIXED)
    env.update(SCRIPTS_DIR=str(SCRIPTS),PLATFORM_DIR=str(PLATFORM),RESULTS_DIR=str(output/'results'),REPORTS_DIR=str(output/'reports'),DESIGN_NAME='ibex_top',LIB_FILES=branch['library']['path'],SC_LEF=branch['lefs'][0]['path'],GLOBAL_ROUTE_ARGS='',DETAILED_ROUTE_ARGS='',PYTHONNOUSERSITE='1',LC_ALL='C',PATH='/usr/bin:/bin',HOME='/home/duhaochen')
    validate_environment(env)
    return env


def derived(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    previous=flow.predecessor(intent['run'],'global-route')
    if previous is None or intent!=flow.identity(intent['run'],'global-route',previous) or checked(stage_input)!=flow.stage_path(root,'global-route')/'stage-input.json':raise ValueError('current-run route intent differs')
    prior=flow.verify_stage(intent['run'],'domain-pg')
    if prior!=read(previous):raise ValueError('PG predecessor differs')
    q=read(prior['producerRequest']);pair=pg.verify(q['stageInput'],prior['producerReceipt'])
    if pair.get('status')!='AUTHENTICATED_FRESH_GEOMETRY_PG_PAIR':raise ValueError('fresh paired PG required')
    effective=pg.validate_effective(pair['effective'],recipe)
    native=flow.stage_path(root,'global-route')/'native';branches={}
    for b in proof.BRANCHES:
        item=pair['branches'][b]
        for k in ('checkpoint','reservation','readback','physical'):proof.owned(item[k],flow.stage_path(root,'domain-pg')/'native') if k!='reservation' else checked(item[k])
        branches[b]={k:item[k] for k in ('checkpoint','reservation','readback','physical')}
    envs={b:environment(effective['branches'][b],native/b) for b in proof.BRANCHES}
    compare_environments(*[envs[b] for b in proof.BRANCHES])
    return dict(schemaVersion=SCHEMA,stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=previous,pgRequest=pair['request'],pgReceipt=pair['receipt'],effective=effective,common=pair['common'],branches=branches,environment=envs,source=ref(__file__),sources=closure(),scripts=tree_refs(SCRIPTS),platform=tree_refs(PLATFORM),design=tree_refs(DESIGN),nativeRoot=str(native),bounds=BOUNDS,eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    q=derived(stage_input)
    if Path(output)!=Path(q['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('route output path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,q);return ref(output)


def recheck(r):
    q=read(r)
    if q!=derived(q['stageInput']):raise ValueError('route predecessor, sources or policy changed')
    return q


def native_argv(q,r,b,out):
    return [q['effective']['openroad']['path'],'-no_init','-exit','-threads','1','-python',q['source']['path'],'native',r['path'],r['sha256'],b,str(out)]


def special_wire_geometry(block):
    """Capture all special-wire shapes, including via identities and boxes."""
    from pdn_landing_odb_v1 import rect
    records=[]
    for net in block.getNets():
        for wire in net.getSWires():
            for box in wire.getWires():
                if box.isVia():
                    via=box.getTechVia() or box.getBlockVia()
                    if not via: raise ValueError('unresolved special-wire via')
                    x,y=box.getViaXY(); shapes=via.getBoxes()
                    if not shapes: raise ValueError('empty special-wire via')
                    for shape in shapes:
                        layer,coords=rect(shape)
                        records.append((net.getName(),'via',via.getName(),layer,tuple((coords[0]+x,coords[1]+y,coords[2]+x,coords[3]+y))))
                else:
                    layer,coords=rect(box)
                    records.append((net.getName(),'shape','',layer,tuple(coords)))
    return [list(item[:4])+[list(item[4])] for item in sorted(records)]


def native(r,b,output):
    from openroad import Tech,Design
    import odb
    import tap_reservation_v2 as taps
    q=recheck(r)
    out=Path(output)
    if b not in proof.BRANCHES or out!=Path(q['nativeRoot'])/b:raise ValueError('route branch/output differs')
    out.mkdir(exist_ok=False);(out/'results').mkdir();(out/'reports').mkdir()
    source=q['branches'][b];branch=q['effective']['branches'][b]
    if {k:os.environ.get(k) for k in q['environment'][b]}!=q['environment'][b]:raise ValueError('actual native environment differs')
    tech=Tech();design=Design(tech);design.readDb(str(checked(source['checkpoint'])))
    tcl(design,'set_thread_count 1\nread_liberty '+quote(checked(branch['library'])))
    tcl(design,placement.base.render_restore(q['effective'],b))
    buffer=branch['roles']['cts_buffer'][0]
    tcl(design,'set acg_route_buf [get_lib_cells '+quote(buffer)+']\n'
        +'if {[llength $acg_route_buf] != 1 || ![get_property $acg_route_buf is_buffer] || [get_property $acg_route_buf dont_use]} {error "selected route buffer is unavailable"}\n'
        +'puts "ACG_ROUTE_BUFFER_READY [get_property $acg_route_buf is_buffer] [get_property $acg_route_buf dont_use]"')
    block=design.getBlock();before=placement.base.snapshot(block)
    original=pg.inventory(block,tech.getDB().getTech(),branch['masterSpec'])
    special_before=special_wire_geometry(block)
    if original!=read(source['physical']):raise ValueError('fresh PG physical inventory differs')
    reservation=read(source['reservation'])
    if reservation['plan'] is not None:taps.audit_reservation(block,reservation['plan'])
    replacement='source /home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow/designs/sky130hd/ibex/fastroute.tcl\nset_propagated_clock [all_clocks]\nputs ACG_FRESH_PG_LOADED'
    checks=units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL')
    action=compile_action(checked(ref(SCRIPTS/'global_route.tcl')).read_text(),replacement,checks)
    (out/'action.tcl').write_text(action)
    tcl(design,action,out/'route-evaluation.json')
    candidate=out/'results'/'5_1_grt.odb';guide=out/'results'/'route.guide';sdc=out/'results'/'5_1_grt.sdc'
    if not candidate.is_file() or not guide.is_file() or guide.stat().st_size==0 or not sdc.is_file() or sdc.stat().st_size==0:raise ValueError('route checkpoint, guides or SDC missing')
    db=odb.dbDatabase.create();odb.read_db(db,str(candidate));reopened=db.getChip().getBlock()
    after=placement.base.snapshot(reopened)
    if after!=before or pg.inventory(reopened,db.getTech(),branch['masterSpec'])!=original or special_wire_geometry(reopened)!=special_before:raise ValueError('route changed actual topology, PG or physical inventory')
    if reservation['plan'] is not None:taps.audit_reservation(reopened,reservation['plan'])
    flow.write_new(out/'before.json',before);flow.write_new(out/'after.json',after);flow.write_new(out/'physical.json',original);flow.write_new(out/'special-wires.json',special_before)
    recheck(r)
    flow.write_new(out/'result.json',dict(schemaVersion=SCHEMA,status='GLOBAL_ROUTE_DIAGNOSTIC_ONLY',request=r,branch=b,input=source['checkpoint'],checkpoint=ref(candidate),guide=ref(guide),sdc=ref(sdc),action=ref(out/'action.tcl'),evaluation=ref(out/'route-evaluation.json'),before=ref(out/'before.json'),after=ref(out/'after.json'),physical=ref(out/'physical.json'),specialWires=ref(out/'special-wires.json'),eligibleForFlow=False,eligibleForPpa=False))


def verify_log(text):
    if 'ACG_ROUTE_BUFFER_READY 1 0' not in text:raise ValueError('actual selected route buffer check missing')
    if 'set_global_routing_random -seed 0' not in text:raise ValueError('actual seed-zero routing command missing')
    return units.verify(text)


def lease_shape(r,out,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-global-route-v1',request=r,outputDir=str(out),cpu=cpu,assignedCpu=cpu,threads=1,serialCalls=2,nativeSecondsPerCall=[CAP,CAP],cleanupSecondsPerCall=4,wallSeconds=2700,noRetry=True,libraryAdmission=False)


def validate_result(q,r,b,out):
    x=read(ref(out/'result.json'));source=q['branches'][b]
    if x.get('schemaVersion')!=SCHEMA or x.get('status')!='GLOBAL_ROUTE_DIAGNOSTIC_ONLY' or x.get('request')!=r or x.get('branch')!=b or x.get('input')!=source['checkpoint'] or x.get('eligibleForFlow') is not False or x.get('eligibleForPpa') is not False:raise ValueError('route result identity differs')
    for key,path in [('checkpoint','results/5_1_grt.odb'),('guide','results/route.guide'),('sdc','results/5_1_grt.sdc'),('action','action.tcl'),('evaluation','route-evaluation.json'),('before','before.json'),('after','after.json'),('physical','physical.json'),('specialWires','special-wires.json')]:
        if x.get(key)!=ref(out/path):raise ValueError('route artifact differs: '+key)
    if read(x['before'])!=read(x['after']) or read(x['physical'])!=read(source['physical']):raise ValueError('actual route topology/physical readback differs')
    expected=compile_action(checked(ref(SCRIPTS/'global_route.tcl')).read_text(),'source /home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow/designs/sky130hd/ibex/fastroute.tcl\nset_propagated_clock [all_clocks]\nputs ACG_FRESH_PG_LOADED',units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'))
    if checked(x['action']).read_text()!=expected:raise ValueError('route action differs')
    return x


def execute(r,l,output):
    started=time.monotonic();q=recheck(r);lease=read(l);out=Path(output)
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,out,lease['cpu']) or os.sched_getaffinity(0)!={lease['cpu']} or str(out)!=q['nativeRoot']:raise ValueError('route allocation/affinity/output differs')
    out.mkdir(exist_ok=False);records={};success=False
    def cancel(signum,frame):
        if signum==signal.SIGALRM:raise TimeoutError('fresh route external deadline')
        raise KeyboardInterrupt('route cancelled')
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
                    remaining=min(CAP,2700-(time.monotonic()-started)-4)
                    if remaining<=0:raise TimeoutError('route outer deadline exhausted')
                    code=p.wait(timeout=remaining)
            finally:
                mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                try:
                    if p is not None:
                        for sig in (signal.SIGTERM,signal.SIGKILL):
                            try:os.killpg(p.pid,sig)
                            except ProcessLookupError:pass
                            try:p.wait(timeout=2)
                            except subprocess.TimeoutExpired:pass
                        live=proof.live_group_members(p.pid)
                        item.update(process=dict(pid=p.pid,pgid=p.pid,argv=argv,exitCode=code,cleanupExitCode=p.returncode,groupAbsent=not live,liveMembers=live,elapsedSeconds=time.monotonic()-t0),nativeLog=ref(log))
                finally:
                    signal.pthread_sigmask(signal.SIG_SETMASK,mask)
            if p is None or code!=0 or item['process']['groupAbsent'] is not True:raise RuntimeError('route failed; no automatic retry or successor')
            validate_result(q,r,b,work);verify_log(checked(item['nativeLog']).read_text());item['result']=ref(work/'result.json')
        success=True
    finally:
        for s,h in saved.items():signal.signal(s,h)
        unchanged=False
        try:checked(r);checked(l);recheck(r);unchanged=True
        finally:
            elapsed=time.monotonic()-started
            flow.write_new(out/'receipt.json',dict(schemaVersion=SCHEMA,status='PAIRED_GLOBAL_ROUTE_DIAGNOSTIC' if success and unchanged and elapsed<=2700 else 'FAILED',request=r,lease=l,stageInput=q['stageInput'],runId=q['runId'],recipe=q['recipe'],commonLockSha256=q['commonLockSha256'],predecessor=q['predecessor'],branches=records,inputsUnchanged=unchanged,elapsedSeconds=elapsed,eligibleForFlow=False,eligibleForPpa=False))
    return ref(out/'receipt.json')


def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);r=receipt['request'];q=recheck(r);out=Path(q['nativeRoot'])
    if q['stageInput']!=stage_input or checked(receipt_ref)!=out/'receipt.json':raise ValueError('route receipt ownership differs')
    if any(receipt.get(k)!=q[k] for k in ('stageInput','runId','recipe','commonLockSha256','predecessor')):raise ValueError('route run identity differs')
    if receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='PAIRED_GLOBAL_ROUTE_DIAGNOSTIC' or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False or set(receipt.get('branches',{}))!=set(proof.BRANCHES) or type(receipt.get('elapsedSeconds')) not in (int,float) or not math.isfinite(receipt['elapsedSeconds']) or not 0<=receipt['elapsedSeconds']<=2700:raise ValueError('completed paired route required')
    lease=read(receipt['lease'])
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,out,lease['cpu']):raise ValueError('route lease differs')
    branches={}
    for b in proof.BRANCHES:
        item=receipt['branches'][b];p=item['process'];work=out/b
        if item['nativeLog']!=ref(out/(b+'.log')) or item['result']!=ref(work/'result.json'):raise ValueError('route process artifact differs')
        if type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid'] or p.get('argv')!=native_argv(q,r,b,work) or p.get('exitCode')!=0 or p.get('cleanupExitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or proof.live_group_members(p['pgid']) or type(p.get('elapsedSeconds')) not in (int,float) or not math.isfinite(p['elapsedSeconds']) or not 0<=p['elapsedSeconds']<=CAP+4:raise ValueError('route process/cleanup differs')
        actual=validate_result(q,r,b,work);observation=verify_log(checked(item['nativeLog']).read_text())
        if read(ref(out/(b+'-process.json')))!=dict(pid=p['pid'],pgid=p['pgid'],argv=p['argv']):raise ValueError('route process sidecar differs')
        branches[b]=dict(checkpoint=actual['checkpoint'],guide=actual['guide'],sdc=actual['sdc'],physical=actual['physical'],specialWires=actual['specialWires'],reservation=q['branches'][b]['reservation'],result=item['result'],process=p,nativeLog=item['nativeLog'],commandUnitsReadback=observation)
    checked(r);checked(receipt_ref);checked(receipt['lease']);recheck(r)
    return dict(status='AUTHENTICATED_FRESH_GLOBAL_ROUTE_PAIR',request=r,receipt=receipt_ref,stageInput=stage_input,effective=q['effective'],common=q['common'],environment=q['environment'],scripts=q['scripts'],platform=q['platform'],branches=branches,eligibleForFlow=False,eligibleForPpa=False)

if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:]
    if action!='native' or len(args)!=2:raise ValueError('native request/hash branch output required')
    native(dict(path=path,sha256=sha),*args)
