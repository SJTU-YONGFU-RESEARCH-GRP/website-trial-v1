"""Fresh paired cell fill and DEF export. Diagnostic, unregistered, no signoff.

A shared authenticated export manifest supplies selected-LEF-specific filler
roles. It is not a qualification flag. Existing gap/PG/body/OBS checks run on
actual current-run geometry and a separately reopened output database.
"""
import importlib,json,math,os,re,signal,subprocess,time
from pathlib import Path
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as closure_helper
import physical_continuation_fill_v1 as fill
import postfill_native_export_v8 as export
import fresh_repaired_area_placement_v1 as placement
from support_role_resolver import lef_blocks
from checked_tcl_eval_v1 import evaluate as tcl

SCHEMA='acg.fresh-fill-export.v1'
STAGE='fill-export'
PREDECESSOR='detail-route'
PREDECESSOR_MODULE='fresh_detail_route_v1'
PREDECESSOR_STATUS='AUTHENTICATED_FRESH_DETAIL_ROUTE_PAIR'
STATUS='AUTHENTICATED_FRESH_FILL_EXPORT_PAIR'
BOUNDS=dict(serialCalls=2,nativeSecondsPerCall=[600,600],cleanupSecondsPerCall=4,wallSeconds=1400,threads=1,noRetry=True)
POLICY=dict(orientation='R0',cellFill='actual-exact-gaps',densityMetalFill=False,antennaRepair=False,
            pgNets={'POWER':'VDD','GROUND':'VSS'},signoff=False)
ref,checked,read=proof.reference,proof.checked,proof.read
HERE=Path(__file__).resolve().parent


def closure():
    return [dict(path=p,sha256=h) for p,h in sorted(closure_helper.closure([Path(__file__),HERE/(PREDECESSOR_MODULE+'.py')]).items())]


def export_manifest(common):
    support=read(common['physicalSupport'])
    if support.get('schemaVersion')!='acg.fresh-physical-support.v1' or 'export' not in support:
        raise NotImplementedError('common physicalSupport.export source manifest is missing')
    if not {'schemaVersion','contactCatalog','export'}<=set(support) or set(support)-{'schemaVersion','contactCatalog','export','ppa'}:
        raise ValueError('exact common physical support schema required')
    for key in ('contactCatalog','export','ppa'):
        if key in support:checked(support[key])
    manifest=read(support['export'])
    if set(manifest)!={'schemaVersion','commonGds','fillerRoles','masters','runtime','technology','layerMap','sourceProofs'} or manifest['schemaVersion']!='acg.fresh-physical-export.v1':
        raise ValueError('exact shared export source manifest required')
    if manifest['commonGds']!=common['commonGds']:raise ValueError('export common GDS differs')
    placement.direct_refs(manifest)
    if not manifest['sourceProofs'] or not isinstance(manifest['masters'],dict) or not isinstance(manifest['fillerRoles'],dict):
        raise ValueError('source/frame and filler role provenance required')
    assemblies=[read(x) for x in manifest['sourceProofs'] if read(x).get('schemaVersion')=='acg.common-gds-assembly.evidence.v1']
    if len(assemblies)!=1 or assemblies[0].get('bundle')!=common['commonGds']:
        raise ValueError('one exact common source assembly binding required')
    ownership={(x['gds']['path'],x['gds']['sha256'],n) for x in assemblies[0]['sourceInventory'] for n in x['masters']}
    for name,item in manifest['masters'].items():
        if not isinstance(item,dict) or not {'gds','lef','top','frameEvidence'}<=set(item) or item['top']!=name or (item['gds']['path'],item['gds']['sha256'],name) not in ownership:
            raise ValueError('export master not bound to common source assembly: '+name)
    return support['export'],manifest


def filler_roles(selected_lef,manifest):
    """Same source-driven rule both branches; no HD fallback/name inference."""
    macros=lef_blocks(checked(selected_lef).read_text(),'MACRO')
    names=manifest['fillerRoles'].get(selected_lef['sha256'])
    if not isinstance(names,list) or not names or names!=sorted(set(names)):
        raise ValueError('selected merged LEF has no exact filler role catalog')
    for name in names:
        if name not in macros or not re.search(r'(?im)^\s*CLASS\s+CORE\s+SPACER\s*;',macros[name]):
            raise ValueError('selected filler absent/not CORE SPACER: '+name)
        pins=lef_blocks(macros[name],'PIN')
        types=[]
        for pin,body in pins.items():
            uses=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',body)
            if len(uses)!=1 or uses[0].upper() not in POLICY['pgNets']:
                raise ValueError('selected filler has unknown/non-PG terminal: '+name+'/'+pin)
            types.append(uses[0].upper())
        if set(types)!=set(POLICY['pgNets']):raise ValueError('selected filler lacks typed supply/body terminals: '+name)
        if name not in manifest['masters']:raise ValueError('selected filler source frame missing: '+name)
    return names


def derived(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    previous=flow.predecessor(intent['run'],STAGE)
    if previous is None or intent!=flow.identity(intent['run'],STAGE,previous) or checked(stage_input)!=flow.stage_path(root,STAGE)/'stage-input.json':
        raise ValueError('fresh fill stage identity/path differs')
    prior=flow.verify_stage(intent['run'],PREDECESSOR)
    if prior!=read(previous):raise ValueError('current-run detail predecessor differs')
    p=read(prior['producerRequest']);pair=importlib.import_module(PREDECESSOR_MODULE).verify(p['stageInput'],prior['producerReceipt'])
    if pair.get('status')!=PREDECESSOR_STATUS:raise ValueError('verified fresh detailed-route pair required')
    from fresh_post_cts_pg_v1 import validate_effective
    effective=validate_effective(pair['effective'],recipe)
    manifest_ref,manifest=export_manifest(recipe['common']);branches={}
    for b in proof.BRANCHES:
        a=pair['branches'][b]
        for k in ('checkpoint','routeDef','sdc','physical','specialWires'):
            proof.owned(a[k],flow.stage_path(root,PREDECESSOR)/'native')
        checked(a['reservation'])
        branches[b]={k:a[k] for k in ('checkpoint','routeDef','sdc','physical','specialWires','reservation')}
        branches[b]['fillCells']=filler_roles(recipe['branches'][b]['lef'],manifest)
    return dict(schemaVersion=SCHEMA,stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=previous,upstreamRequest=pair['request'],upstreamReceipt=pair['receipt'],effective=effective,common=recipe['common'],exportManifest=manifest_ref,branches=branches,source=ref(__file__),sources=closure(),policy=POLICY,bounds=BOUNDS,nativeRoot=str(flow.stage_path(root,STAGE)/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    q=derived(stage_input)
    if Path(output)!=Path(q['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive fill prepared path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,q);return ref(output)


def recheck(r,deep=True):
    q=read(r)
    if deep:
        if q!=derived(q['stageInput']):raise ValueError('fill predecessor/source/policy differs')
    else:
        if q.get('schemaVersion')!=SCHEMA or q.get('source')!=ref(__file__) or q.get('sources')!=closure() or q.get('policy')!=POLICY or q.get('bounds')!=BOUNDS or any(q.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('sealed fill policy/source differs')
        placement.direct_refs(q)
    return q


def regular_wires(block,odb):
    # Existing decoder handles this installed SWIG binding; preserve exact net
    # ownership too by collecting one actual net at a time, never nulling names.
    from paired_physical_flow_v1 import _collect_final
    data=_collect_final(block,odb)
    # Collector's geometry + regular wire count are retained alongside exact DEF
    # signal NETS text below. PG special wires have their own full inventory.
    return dict(geometry=sorted(data['regularWires'],key=lambda x:json.dumps(x,sort_keys=True)),netCount=data['regularWireNetCount'])


def signal_def(text):
    sections=re.findall(r'(?ms)^NETS\s+\d+\s*;.*?^END NETS\s*$',text)
    if len(sections)!=1:raise ValueError('one actual signal NETS section required')
    return re.sub(r'\s+',' ',sections[0]).strip()


def native_argv(q,r,b,out):
    return [q['effective']['openroad']['path'],'-no_init','-exit','-threads','1','-python',q['source']['path'],'native',r['path'],r['sha256'],b,str(out)]


def native(r,b,output):
    from openroad import Tech,Design
    import odb
    import fresh_global_route_v1 as route
    q=recheck(r,deep=False);out=Path(output)
    if b not in proof.BRANCHES or out!=Path(q['nativeRoot'])/b:raise ValueError('fill native branch/output differs')
    out.mkdir(exist_ok=False);item=q['branches'][b];selected=q['effective']['branches'][b]
    tech=Tech();design=Design(tech);design.readDb(str(checked(item['checkpoint'])));db=tech.getDB();block=design.getBlock()
    if db.getTech().getDbUnitsPerMicron()!=1000:raise ValueError('unsupported actual fill DBU')
    special=route.special_wire_geometry(block);wires=regular_wires(block,odb)
    if special!=read(item['specialWires']):raise ValueError('detail supply geometry changed')
    # Load only the selected merged LEF; no hidden additional library closure.
    names=item['fillCells']
    if any(db.findMaster(n) is None for n in names):tcl(design,'read_lef '+__import__('cts_checkpoint_v2').quote(checked(selected['lefs'][0])))
    occupied={i.getMaster().getName() for i in block.getInsts()}
    if not occupied<=set(selected['allowedMasters']):raise ValueError('unselected occupied master before fill')
    catalog=fill.catalog_from_database(db,{n:selected['lefs'][0] for n in names},POLICY['pgNets'],names,occupied)
    actual=fill.apply_fill(block,db,catalog,names)
    candidate=out/'filled.odb';design.writeDb(str(candidate))
    fresh_tech=Tech();fresh=Design(fresh_tech);fresh.readDb(str(candidate));after=fresh.getBlock()
    snapshot=fill.snapshot_block(after)
    audit=fill.audit_readback(actual['plan']['sourceSnapshot'],snapshot,actual['plan'])
    if route.special_wire_geometry(after)!=special or regular_wires(after,odb)!=wires:raise ValueError('fill changed routed signal/PG geometry')
    target=out/'final.def';tcl(fresh,'write_def '+__import__('cts_checkpoint_v2').quote(target))
    if signal_def(target.read_text())!=signal_def(checked(item['routeDef']).read_text()):raise ValueError('fill changed signal net routing/connectivity')
    inv=export.snapshot(after);inv['typedPgShapes']=export.typed_pg_shapes(after,odb)
    for filename,value in [('plan.json',actual['plan']),('readback.json',snapshot),('audit.json',audit),('inventory.json',inv),('special-wires.json',special),('regular-wires.json',wires)]:flow.write_new(out/filename,value)
    placement.direct_refs(q)
    result=dict(schemaVersion=SCHEMA,status='ACTUAL_GAPS_FILLED_EXPORTED',request=r,branch=b,input=item['checkpoint'],checkpoint=ref(candidate),routeDef=ref(target),sdc=item['sdc'],reservation=item['reservation'],**{k:ref(out/v) for k,v in dict(plan='plan.json',readback='readback.json',audit='audit.json',inventory='inventory.json',specialWires='special-wires.json',regularWires='regular-wires.json').items()},eligibleForFlow=False,eligibleForPpa=False)
    flow.write_new(out/'result.json',result)


def validate_result(q,r,b):
    root=Path(q['nativeRoot'])/b;x=read(ref(root/'result.json'))
    if x.get('schemaVersion')!=SCHEMA or x.get('status')!='ACTUAL_GAPS_FILLED_EXPORTED' or x.get('request')!=r or x.get('branch')!=b or x.get('input')!=q['branches'][b]['checkpoint'] or any(x.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')):raise ValueError('actual fill result differs')
    files=dict(checkpoint='filled.odb',routeDef='final.def',plan='plan.json',readback='readback.json',audit='audit.json',inventory='inventory.json',specialWires='special-wires.json',regularWires='regular-wires.json')
    for k,v in files.items():
        if x.get(k)!=ref(root/v):raise ValueError('fill output binding differs: '+k)
    plan=read(x['plan']);audit=fill.audit_readback(plan['sourceSnapshot'],read(x['readback']),plan)
    if audit!=read(x['audit']) or plan['fillCells']!=q['branches'][b]['fillCells']:raise ValueError('exact gap/readback evidence differs')
    if x['sdc']!=q['branches'][b]['sdc'] or x['reservation']!=q['branches'][b]['reservation'] or read(x['specialWires'])!=read(q['branches'][b]['specialWires']):raise ValueError('supply/constraint/reservation preservation differs')
    if signal_def(checked(x['routeDef']).read_text())!=signal_def(checked(q['branches'][b]['routeDef']).read_text()):raise ValueError('serialized signal route changed')
    return x


def lease_shape(r,out,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',task=SCHEMA,request=r,outputDir=str(out),cpu=cpu,threads=1,serialCalls=2,nativeSecondsPerCall=BOUNDS['nativeSecondsPerCall'],cleanupSecondsPerCall=4,outerWallSeconds=BOUNDS['wallSeconds'],noRetry=True,maxConcurrentNative=1,libraryAdmission=False)


def execute(r,l,out):return execute_pair(__import__(__name__,fromlist=['']),r,l,out)


def execute_pair(owner,r,l,out):
    """Whole invocation needs an external hard watchdog; local time includes preflight."""
    start=time.monotonic();q=owner.recheck(r);allocation=read(l);out=Path(out)
    if type(allocation.get('cpu')) is not int or allocation!=owner.lease_shape(r,out,allocation['cpu']) or os.sched_getaffinity(0)!={allocation['cpu']} or str(out)!=q['nativeRoot']:raise ValueError('exact allocation/affinity/output required')
    out.mkdir(exist_ok=False);records={};success=False;failure=None
    def cancel(s,f):
        if s==signal.SIGALRM:raise TimeoutError('external deadline')
        raise KeyboardInterrupt('cancelled')
    saved={s:signal.getsignal(s) for s in (signal.SIGTERM,signal.SIGINT,signal.SIGALRM)}
    for s in saved:signal.signal(s,cancel)
    try:
        for index,b in enumerate(proof.BRANCHES):
            owner.recheck(r,deep=False);checked(l)
            if owner.BOUNDS['wallSeconds']-(time.monotonic()-start)<=4:raise TimeoutError('outer budget exhausted before spawn')
            root=out/b;log=out/(b+'.log');argv=owner.native_argv(q,r,b,root);p=None;code=None;t0=time.monotonic();item={};records[b]=item
            env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')};env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONNOUSERSITE='1')
            try:
                with log.open('xb') as stream:
                    mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                    try:
                        p=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,env=env,start_new_session=True,preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,mask))
                        flow.write_new(out/(b+'-process.json'),dict(pid=p.pid,pgid=p.pid,argv=argv))
                    finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                    cap=min(owner.BOUNDS['nativeSecondsPerCall'][index],owner.BOUNDS['wallSeconds']-(time.monotonic()-start)-4)
                    if cap<=0:raise TimeoutError('outer budget exhausted')
                    code=p.wait(timeout=cap)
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
            if p is None or code!=0 or item['process']['groupAbsent'] is not True:raise RuntimeError('native failure; no successor/retry')
            owner.validate_result(q,r,b);item['result']=ref(root/'result.json')
        success=True
    except BaseException as exc:failure=dict(type=type(exc).__name__,message=str(exc));raise
    finally:
        for s,h in saved.items():signal.signal(s,h)
        unchanged=False
        try:owner.recheck(r);checked(l);unchanged=True
        finally:
            elapsed=time.monotonic()-start
            flow.write_new(out/'receipt.json',dict(schemaVersion=owner.SCHEMA,status=owner.STATUS if success and unchanged and elapsed<=owner.BOUNDS['wallSeconds'] else 'FAILED',request=r,lease=l,stageInput=q['stageInput'],branches=records,inputsUnchanged=unchanged,elapsedSeconds=elapsed,failure=failure,eligibleForFlow=False,eligibleForPpa=False))
    return ref(out/'receipt.json')


def verify_pair(owner,stage_input,receipt_ref):
    receipt=read(receipt_ref);r=receipt['request'];q=owner.recheck(r);root=Path(q['nativeRoot'])
    if q['stageInput']!=stage_input or checked(receipt_ref)!=root/'receipt.json' or receipt.get('schemaVersion')!=owner.SCHEMA or receipt.get('status')!=owner.STATUS or receipt.get('inputsUnchanged') is not True or any(receipt.get(k) is not False for k in ('eligibleForFlow','eligibleForPpa')) or set(receipt.get('branches',{}))!=set(proof.BRANCHES):raise ValueError('completed fresh pair required')
    proof.assert_finite_time(receipt['elapsedSeconds'],owner.BOUNDS['wallSeconds'])
    allocation=read(receipt['lease'])
    if type(allocation.get('cpu')) is not int or allocation!=owner.lease_shape(r,root,allocation['cpu']):raise ValueError('execution lease differs')
    branches={}
    for i,b in enumerate(proof.BRANCHES):
        item=receipt['branches'][b];p=item['process']
        if item.get('result')!=ref(root/b/'result.json') or item.get('nativeLog')!=ref(root/(b+'.log')) or p.get('argv')!=owner.native_argv(q,r,b,root/b) or type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid'] or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or proof.live_group_members(p['pgid']):raise ValueError('actual native execution/cleanup differs')
        proof.assert_finite_time(p['elapsedSeconds'],owner.BOUNDS['nativeSecondsPerCall'][i]+4)
        branches[b]=dict(owner.validate_result(q,r,b),result=item['result'],process=p,nativeLog=item['nativeLog'])
    owner.recheck(r);checked(receipt_ref);checked(receipt['lease'])
    return dict(status=owner.STATUS,request=r,receipt=receipt_ref,stageInput=stage_input,effective=q['effective'],common=q['common'],branches=branches,eligibleForFlow=False,eligibleForPpa=False)


def verify(stage_input,receipt_ref):return verify_pair(__import__(__name__,fromlist=['']),stage_input,receipt_ref)

if __name__=='__main__':
    import sys
    action,path,sha,b,out=sys.argv[1:]
    if action!='native':raise ValueError('native request/hash branch/output required')
    native(dict(path=path,sha256=sha),b,out)
