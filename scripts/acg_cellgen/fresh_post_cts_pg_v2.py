"""Current-run physical PG producer; no historical replay authority or STA.

Six serial children retain reconnect, generation, and independent serialized
readback checkpoints. Only the final readback establishes geometry-only PG.
Unregistered; no flow/PPA/body-distance/DRC authorization is produced.
"""
import importlib,json,math,os,signal,subprocess,time
from collections import Counter
from pathlib import Path
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import physical_continuation_closure_v1 as source_closure
import postcts_pg_reconnect_v7 as reconnect
import paired_split_pdn_handoff_v8 as invariant
import pdn_landing_generation_stage_v2 as generation
import pdn_landing_generation_contract_v1 as checkpoint
import pdn_landing_split_readback_v3 as readback
import pdn_landing_readback_v6 as pg_readback
import fresh_repaired_area_placement_v1 as placement
import fresh_pre_cts_repair_v2 as repair_policy
import repaired_area_floorplan_v3 as physical_floor
from checked_tcl_eval_v1 import evaluate as tcl

SCHEMA='acg.fresh-post-cts-pg.v2'
PHASES=('reconnect','generate','readback')
CAPS={'reconnect':240,'generate':1200,'readback':1200}
BOUNDS=dict(serialCalls=6,nativeSecondsPerCall=[240,1200,1200]*2,cleanupSecondsPerCall=4,
            wallSeconds=5500,threads=1,noRetry=True)
POLICY=dict(schemaVersion=SCHEMA,orientation='R0',nets={'VDD':'POWER','VSS':'GROUND'},
    maxCandidates=250000,graphBinSize=10000,generation='CHECKPOINT_ONLY',
    success='independent serialized exact-union and all M1 supply seeds reach met5',
    scope='geometry_only',sta=False,existingRouting='reject',
    bodyCoverage=False,antennaRepair=False,densityMetalFill=False)
ref,checked,read,digest=proof.reference,proof.checked,proof.read,proof.digest
HERE=Path(__file__).resolve().parent


def closure():
    # The lazy upstream import is explicitly included, never accepted by a flag.
    roots=[Path(__file__),HERE/'fresh_cts_v1.py']
    return [dict(path=p,sha256=h) for p,h in sorted(source_closure.closure(roots).items())]


def context(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    prior=flow.predecessor(intent['run'],'domain-pg')
    if intent!=flow.identity(intent['run'],'domain-pg',prior) or checked(stage_input)!=flow.stage_path(root,'domain-pg')/'stage-input.json':
        raise ValueError('fresh PG current-run stage identity/path differs')
    if prior is None:raise ValueError('verified current-run CTS predecessor required')
    return intent,run,recipe,root


def predecessor_evidence(intent):
    prior=flow.verify_stage(intent['run'],'cts')
    if prior!=read(intent['predecessor']):raise ValueError('current-run CTS predecessor differs')
    request=read(prior['producerRequest'])
    return importlib.import_module('fresh_cts_v1').verify(request['stageInput'],prior['producerReceipt'])


def validate_effective(effective,recipe):
    if (effective.get('openroad')!=proof.toolchain_openroad(recipe['common'])
        or effective.get('setRC')!=recipe['common']['rc'] or set(effective.get('branches',{}))!=set(proof.BRANCHES)):
        raise ValueError('common runtime/RC or paired inventory differs')
    for b in proof.BRANCHES:
        item=effective['branches'][b];selected=recipe['branches'][b]
        if item.get('library')!=selected['liberty'] or item.get('lefs')!=[selected['lef']] or item.get('additionalLefs')!=[]:
            raise ValueError('selected branch Liberty/merged LEF differs: '+b)
        if item.get('manifest',{}).get('renderedSdc')!=recipe['common']['sdc']:
            raise ValueError('common constraint source differs: '+b)
        allowed=item.get('allowedMasters');spec=item.get('masterSpec')
        if not isinstance(allowed,list) or not allowed or len(allowed)!=len(set(allowed)) or not isinstance(spec,dict) or set(allowed)!=set(spec):
            raise ValueError('complete selected master specification required: '+b)
        for name in allowed:
            size=spec[name].get('sizeUm')
            if not isinstance(size,list) or len(size)!=2 or any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in size):
                raise ValueError('invalid selected master dimensions: '+name)
    return effective


def checked_floorplan_reservation(root, branch, reservation):
    expected = flow.stage_path(root, 'floorplan') / 'native' / branch / 'reservation.json'
    if proof.owned(reservation, expected.parent) != expected:
        raise ValueError('reservation is not the current branch floorplan artifact')


def derived(stage_input):
    intent,run,recipe,root=context(stage_input);pair=predecessor_evidence(intent)
    if pair.get('status')!='AUTHENTICATED_FRESH_STRUCTURAL_CTS_PAIR' or pair.get('stageInput',{}).get('path')!=str(flow.stage_path(root,'cts')/'stage-input.json'):
        raise ValueError('actual fresh current-run paired CTS required')
    effective=validate_effective(pair['effective'],recipe);branches={}
    repaired=flow.verify_stage(intent['run'],'repair')
    repair_request=read(repaired['producerRequest'])
    repair_pair=repair_policy.verify(repair_request['stageInput'],repaired['producerReceipt'])
    if repair_pair.get('status')!='AUTHENTICATED_FRESH_INSERTION_PAIR':
        raise ValueError('current-run repair policy proof required')
    repair_receipt=read(repaired['producerReceipt'])
    for b in proof.BRANCHES:
        actual=pair['branches'][b]
        proof.owned(actual['checkpoint'],flow.stage_path(root,'cts')/'native'/b)
        # CTS retains the verified placement's floorplan-owned reservation.
        checked_floorplan_reservation(root,b,actual['reservation'])
        result_ref=repair_receipt['branches'][b]['result']
        expected=flow.stage_path(root,'repair')/'native'/b/'result.json'
        if checked(result_ref)!=expected or read(result_ref)!=repair_pair['branches'][b]:
            raise ValueError('repair ledger result ownership differs')
        branches[b]={k:actual[k] for k in ('checkpoint','reservation')}
        branches[b]['repairResult']=result_ref
    return dict(schemaVersion=SCHEMA,status='PREPARED_FRESH_POST_CTS_PG',stageInput=stage_input,
        run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],
        predecessor=intent['predecessor'],ctsRequest=pair['request'],ctsReceipt=pair['receipt'],
        effective=effective,branches=branches,common=recipe['common'],policy=POLICY,bounds=BOUNDS,
        source=ref(__file__),sources=closure(),nativeRoot=str(flow.stage_path(root,'domain-pg')/'native'),
        eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    req=derived(stage_input)
    if Path(output)!=Path(req['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive prepared path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,req);return ref(output)


def recheck(request_ref,deep=True):
    req=read(request_ref)
    if deep:
        if req!=derived(req['stageInput']):raise ValueError('fresh PG predecessor/source/policy changed')
    else:
        if (req.get('schemaVersion')!=SCHEMA or req.get('policy')!=POLICY or req.get('bounds')!=BOUNDS
            or req.get('source')!=ref(__file__) or req.get('sources')!=closure()
            or req.get('eligibleForFlow') is not False or req.get('eligibleForPpa') is not False):
            raise ValueError('sealed PG source/policy differs')
        placement.direct_refs(req)
        intent=read(req['stageInput'])
        if intent.get('stage')!='domain-pg' or any(intent.get(k)!=req.get(k) for k in ('run','runId','recipe','commonLockSha256','predecessor')):
            raise ValueError('sealed PG identity differs')
        if req['nativeRoot']!=str(Path(req['stageInput']['path']).parent/'native'):raise ValueError('sealed PG ownership differs')
    return req


def supported_master_geometry(master):
    """Explain unsupported source geometry per master/pin, before any mutation.

    Body metadata remains preserved; only the existing graph's exact typed body
    tuples are supported. This is a collector capability check, not body coverage.
    """
    from pdn_landing_odb_v1 import rect
    from pdn_landing_pg_graph_v2 import ORDER
    name=master.getName()
    def shape(z,owner):
        try:return rect(z)[0]
        except ValueError as exc:raise ValueError('unsupported selected source geometry: '+name+'/'+owner+': '+str(exc)) from exc
    for z in master.getObstructions():shape(z,'OBS')
    m1_supplies=set()
    for term in master.getMTerms():
        typ=str(term.getSigType());pin=term.getName();count=0
        for mpin in term.getMPins():
            for z in mpin.getGeometry():
                layer=shape(z,pin);count+=1
                if typ in ('POWER','GROUND'):
                    net='VDD' if typ=='POWER' else 'VSS'
                    if layer=='met1':m1_supplies.add(net)
                    body=(pin,layer,net,typ)
                    if layer in ('nwell','pwell'):
                        if body not in (('VNB','pwell','VSS','GROUND'),('VPB','nwell','VDD','POWER'),('VGND','pwell','VSS','GROUND'),('VPWR','nwell','VDD','POWER')):
                            raise ValueError('unsupported selected source body pin: '+name+'/'+pin+' '+str(body))
                    elif layer not in ORDER:raise ValueError('unsupported selected source typed PG layer: '+name+'/'+pin+' '+layer)
        if not count:raise ValueError('selected source pin has no geometry: '+name+'/'+pin)
    if m1_supplies!=set(POLICY['nets']):raise ValueError('unsupported selected source M1 supply seeds: '+name+' missing '+str(sorted(set(POLICY['nets'])-m1_supplies)))
    return True


def inventory(block,tech,spec):
    """Actual full master usage, row/track/BPin identity; no seven-cell census."""
    counts=Counter();seen=set()
    for inst in block.getInsts():
        master=inst.getMaster();name=master.getName();counts[name]+=1
        if name not in spec:raise ValueError('actual master missing selected source specification: '+name)
        size=[master.getWidth()/tech.getDbUnitsPerMicron(),master.getHeight()/tech.getDbUnitsPerMicron()]
        if size!=spec[name]['sizeUm']:raise ValueError('actual selected master dimensions differ: '+name)
        if str(inst.getOrient())!='R0':raise ValueError('unsupported actual master orientation: '+name+'/'+inst.getName())
        if name not in seen:supported_master_geometry(master);seen.add(name)
    if not counts:raise ValueError('empty actual selected inventory')
    def rect(r):return [r.xMin(),r.yMin(),r.xMax(),r.yMax()]
    rows=[]
    for r in block.getRows():
        s=r.getSite();rows.append([r.getName(),list(r.getOrigin()),str(r.getOrient()),r.getSiteCount(),r.getSpacing(),s.getName(),s.getWidth(),s.getHeight(),rect(r.getBBox())])
    ports=[]
    for b in block.getBTerms():
        boxes=[]
        for pin in b.getBPins():
            for box in pin.getBoxes():boxes.append([box.getTechLayer().getName(),rect(box)])
        ports.append([b.getName(),str(b.getSigType()),b.getNet().getName() if b.getNet() else None,sorted(boxes)])
    return dict(masterCounts=dict(sorted(counts.items())),dbu=tech.getDbUnitsPerMicron(),grid=tech.getManufacturingGrid(),
        rows=sorted(rows),tracks=physical_floor.track_inventory(block,tech),ports=sorted(ports),die=rect(block.getDieArea()),core=rect(block.getCoreArea()))


def native_argv(req,r,b,phase,work):
    return [req['effective']['openroad']['path'],'-no_init','-exit','-threads','1','-python',req['source']['path'],'native',r['path'],r['sha256'],b,phase,str(work)]


def verify_repair_pg_discharge(topology,before,after):
    """Discharge each authenticated repair-inserted PG terminal against actual serialized PG."""
    if topology.get('policySchema')!='acg.repair-equivalent-replacement-policy.v1' or topology.get('expectedRails')!={'POWER':'VDD','GROUND':'VSS'}:
        raise ValueError('repair policy or typed rails differ')
    ledger=topology.get('insertedInstances')
    if not isinstance(ledger,list) or len(ledger)!=topology.get('insertedCount'):
        raise ValueError('complete inserted instance ledger required')
    a={(x['instance'],x['pin']):x for x in before['terminals']}
    z={(x['instance'],x['pin']):x for x in after['terminals']}
    seen=set();count=0;pending=0
    for item in ledger:
        name=item.get('instance');pg=item.get('pg')
        if not isinstance(name,str) or not name or name in seen or not isinstance(pg,dict) or not pg:
            raise ValueError('invalid inserted instance ledger')
        seen.add(name)
        for pin,old in pg.items():
            key=(name,pin);typ=old.get('type');rail=topology['expectedRails'].get(typ)
            if rail is None or old.get('net') not in (None,rail):raise ValueError('invalid original inserted PG')
            pending+=old.get('net') is None
            x=a.get(key);y=z.get(key)
            if not x or not y or x['type']!=typ or x['net'] not in ((None,rail) if old['net'] is None else (rail,)) or y['type']!=typ or y['net']!=rail or y['netType']!=typ or y['special'] is not True:
                raise ValueError('inserted PG not discharged on exact typed rail')
            count+=1
    if pending!=topology.get('unboundInsertedPgPins'):
        raise ValueError('pending inserted PG ledger count differs')
    return dict(status='ALL_INSERTED_PG_BOUND',instances=len(ledger),terminals=count,formerlyUnbound=pending)

def native(r,b,phase,output):
    req=recheck(r,deep=False)
    if b not in proof.BRANCHES or phase not in PHASES or Path(output)!=Path(req['nativeRoot'])/b/phase:raise ValueError('native branch/phase/ownership differs')
    from openroad import Tech,Design
    import odb
    root=Path(req['nativeRoot'])/b;out=Path(output)
    def load(p):
        t=Tech();d=Design(t);tcl(d,'read_db {'+str(p)+'}');return t,d
    spec=req['effective']['branches'][b]['masterSpec']
    if phase=='reconnect':
        out.mkdir(exist_ok=False);origin=req['branches'][b]['checkpoint'];t,d=load(origin['path'])
        geometry=inventory(d.getBlock(),t.getDB().getTech(),spec);before=reconnect.capture(d.getBlock(),origin)
        if geometry['dbu']!=1000 or geometry['grid']!=5:raise ValueError('unsupported actual PG DBU/manufacturing grid')
        reconnect.connect(d,before['terminals']);candidate=out/'reconnected.odb';tcl(d,'write_db {'+str(candidate)+'}')
        t2,d2=load(candidate);after=reconnect.capture(d2.getBlock(),ref(candidate));counts=invariant.validate_reconnect(before,after)
        repair_pg=verify_repair_pg_discharge(read(req['branches'][b]['repairResult'])['topology'],before,after)
        if inventory(d2.getBlock(),t2.getDB().getTech(),spec)!=geometry:raise ValueError('reconnect changed actual physical inventory')
        for n,v in [('before.json',before),('after.json',after),('physical.json',geometry)]:flow.write_new(out/n,v)
        result=dict(schemaVersion=SCHEMA,status='RECONNECTED_ONLY',branch=b,input=origin,checkpoint=ref(candidate),before=ref(out/'before.json'),after=ref(out/'after.json'),physical=ref(out/'physical.json'),counts=counts,repairPgDischarge=repair_pg,eligibleForFlow=False,eligibleForPpa=False)
    elif phase=='generate':
        qref=ref(root/'generation-request.json');q=read(qref)
        if q!=generation_request(req,b,root):raise ValueError('generation request differs')
        generation.main(qref['path']);checkpoint.validate_checkpoint(q,qref['sha256'])
        result=dict(schemaVersion=SCHEMA,status='CHECKPOINT_ONLY',branch=b,generationRequest=qref,checkpoint=ref(out/'candidate.odb'),generationResult=ref(out/'generation-result.json'),eligibleForFlow=False,eligibleForPpa=False)
    else:
        mref=ref(root/'readback-request.json');m=read(mref)
        if m!=readback_request(req,b,root):raise ValueError('readback manifest differs')
        readback.main(mref['path'],mref['sha256']);actual=read(ref(out/'result.json'));require_graph(actual['proof'])
        t,d=load(m['candidate']);physical=inventory(d.getBlock(),t.getDB().getTech(),spec)
        if physical!=read(ref(root/'reconnect'/'physical.json')):raise ValueError('PG changed rows/tracks/ports/actual master inventory')
        flow.write_new(out/'physical.json',physical)
        result=dict(schemaVersion=SCHEMA,status='GEOMETRY_ONLY_PG',branch=b,checkpoint=ref(m['candidate']),readback=ref(out/'result.json'),manifest=mref,physical=ref(out/'physical.json'),eligibleForFlow=False,eligibleForPpa=False)
    recheck(r,deep=False);result.update(request=r,phase=phase)
    flow.write_new(out/'phase-result.json',result)


def generation_request(req,b,root):
    # Build the same prepared kernel request without ancestry or old ODB authority.
    origin=ref(root/'reconnect'/'reconnected.odb');tech=req['common']['technologyLef']
    bindings={x['path']:x['sha256'] for x in req['sources']}
    for x in (origin,tech,req['effective']['openroad'],req['branches'][b]['checkpoint']):checked(x);bindings[x['path']]=x['sha256']
    return dict(schema='acg.placed-pdn-stage.v1',eligibleForFlow=False,inputOdb=origin['path'],technologyPath=tech['path'],technologyDigest=tech['sha256'],outputDir=str(root/'generate'),openroadExecutable=req['effective']['openroad']['path'],runnerPath=str(HERE/'fresh_post_cts_pg_v2.py'),stagePath=str(HERE/'pdn_landing_generation_stage_v2.py'),timeoutSeconds=1200,cleanupSeconds=4,maxCandidates=POLICY['maxCandidates'],bindings=dict(sorted(bindings.items())))


def readback_request(req,b,root):
    qref=ref(root/'generation-request.json');q=read(qref);seal=checkpoint.validate_checkpoint(q,qref['sha256'])
    bindings=dict(q['bindings']);bindings.update(seal['artifacts']);bindings[qref['path']]=qref['sha256']
    for name in ('generation-result.json',):
        x=ref(root/'generate'/name);bindings[x['path']]=x['sha256']
    m=dict(schema='acg.pdn-readback-resume.v1',eligibleForFlow=False,originalRequest=qref['path'],generationResult=str(root/'generate'/'generation-result.json'),output=str(root/'readback'),script=str(HERE/'pdn_landing_split_readback_v3.py'),runner=str(HERE/'fresh_post_cts_pg_v2.py'),supervisor=str(HERE/'fresh_post_cts_pg_v2.py'),openroad=req['effective']['openroad']['path'],bindings=dict(sorted(bindings.items())))
    for key,name in [('candidate','candidate.odb'),('striped','striped-checkpoint.odb'),('ledger','ledger.json'),('extensions','stripe-extensions.json'),('candidates','edge-candidates.json'),('rejected','rejected-stripe-extensions.json'),('operands','edge-operands-digest.json')]:m[key]=str(root/'generate'/name)
    readback.check(m);return m


def require_graph(value):
    if value.get('schema')!='acg.pdn-landing-readback.v1' or value.get('qualification')!='geometry_only' or value.get('union',{}).get('exact') is not True or value['union'].get('mismatches')!=[]:raise ValueError('independent exact PG wire union required')
    graph=value.get('pgGraph',{})
    if set(graph)!=set(POLICY['nets']):raise ValueError('both actual PG graphs required')
    for net,g in graph.items():
        if type(g.get('seedCount')) is not int or g['seedCount']<=0 or g.get('allSeedsReachMet5') is not True or g.get('unconnectedSeedIndexes')!=[]:raise ValueError('disconnected actual PG seeds: '+net)


def validate_phase(req,r,b,phase,work):
    actual=read(ref(work/'phase-result.json'))
    status={'reconnect':'RECONNECTED_ONLY','generate':'CHECKPOINT_ONLY','readback':'GEOMETRY_ONLY_PG'}[phase]
    if (actual.get('schemaVersion')!=SCHEMA or actual.get('status')!=status or actual.get('request')!=r or actual.get('branch')!=b or actual.get('phase')!=phase or actual.get('eligibleForFlow') is not False or actual.get('eligibleForPpa') is not False):raise ValueError('phase identity/scope differs')
    placement.direct_refs(actual)
    if phase=='reconnect':
        if actual['input']!=req['branches'][b]['checkpoint'] or actual['checkpoint']!=ref(work/'reconnected.odb'):raise ValueError('reconnect origin/output differs')
        if actual['before']!=ref(work/'before.json') or actual['after']!=ref(work/'after.json') or actual['physical']!=ref(work/'physical.json'):raise ValueError('reconnect inventory ownership differs')
        before,after=read(actual['before']),read(actual['after'])
        if before.get('odb')!=actual['input'] or after.get('odb')!=actual['checkpoint'] or invariant.validate_reconnect(before,after)!=actual['counts']:raise ValueError('reconnect invariant differs')
        if actual.get('repairPgDischarge')!=verify_repair_pg_discharge(read(req['branches'][b]['repairResult'])['topology'],before,after):raise ValueError('repair PG discharge differs')
    elif phase=='generate':
        qref=ref(work.parent/'generation-request.json');q=read(qref)
        if q!=generation_request(req,b,work.parent) or actual['generationRequest']!=qref or actual['generationResult']!=ref(work/'generation-result.json') or actual['checkpoint']!=ref(work/'candidate.odb'):raise ValueError('generation ownership differs')
        checkpoint.validate_checkpoint(q,qref['sha256'])
    else:
        mref=ref(work.parent/'readback-request.json');m=read(mref)
        if m!=readback_request(req,b,work.parent) or actual['manifest']!=mref or actual['checkpoint']!=ref(m['candidate']) or actual['readback']!=ref(work/'result.json') or actual['physical']!=ref(work/'physical.json'):raise ValueError('readback ownership differs')
        result=read(actual['readback'])
        if result.get('schema')!='acg.pdn-readback-resume-result.v1' or result.get('status')!='PASS' or result.get('manifestSha256')!=mref['sha256'] or result.get('originalRequest')!=m['originalRequest'] or result.get('eligibleForFlow') is not False:raise ValueError('readback source/result differs')
        require_graph(result['proof'])
        if read(actual['physical'])!=read(ref(work.parent/'reconnect'/'physical.json')):raise ValueError('serialized physical inventory changed')
    return actual


def lease_shape(r,out,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-post-cts-pg-v2',request=r,outputDir=str(out),cpu=cpu,assignedCpu=cpu,threads=1,serialCalls=6,nativeSecondsPerCall=BOUNDS['nativeSecondsPerCall'],cleanupSecondsPerCall=4,wallSeconds=BOUNDS['wallSeconds'],noRetry=True,libraryAdmission=False)


def execute(r,l,out):
    # External owner supervisor bounds the entire invocation, including imports
    # and this preflight; elapsed/case budgets must include it as well.
    start=time.monotonic()
    req=recheck(r);lease=read(l);out=Path(out)
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,out,lease['cpu']) or os.sched_getaffinity(0)!={lease['cpu']}:raise ValueError('exact PG allocation/singleton affinity required')
    if str(out)!=req['nativeRoot']:raise ValueError('exclusive PG output differs')
    out.mkdir(exist_ok=False);records={};success=False;failure=None
    def cancel(signum,frame):
        if signum==signal.SIGALRM:raise TimeoutError('fresh PG external deadline')
        raise KeyboardInterrupt('fresh PG cancelled')
    saved={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM,signal.SIGALRM)}
    for s in saved:signal.signal(s,cancel)
    try:
        for b in proof.BRANCHES:
            root=out/b;root.mkdir();records[b]={}
            for phase in PHASES:
                checked(r);checked(l);recheck(r,deep=False)
                if BOUNDS['wallSeconds']-(time.monotonic()-start)<=4:raise TimeoutError('outer PG deadline exhausted before launch')
                if phase=='generate':flow.write_new(root/'generation-request.json',generation_request(req,b,root))
                if phase=='readback':flow.write_new(root/'readback-request.json',readback_request(req,b,root))
                work=root/phase;argv=native_argv(req,r,b,phase,work);log=root/(phase+'.log');p=None;code=None;t0=time.monotonic();item={};records[b][phase]=item
                env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')};env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONNOUSERSITE='1')
                try:
                    with log.open('xb') as stream:
                        mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                        try:
                            p=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,env=env,start_new_session=True,
                                preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,mask))
                            flow.write_new(root/(phase+'-process.json'),dict(pid=p.pid,pgid=p.pid,argv=argv))
                        finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                        cap=min(CAPS[phase],BOUNDS['wallSeconds']-(time.monotonic()-start)-4)
                        if cap<=0:raise TimeoutError('outer PG deadline exhausted')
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
                        for s in saved:signal.signal(s,cancel)
                        signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                if p is None or code!=0 or item['process']['groupAbsent'] is not True:raise RuntimeError('PG phase failed; no automatic retry/successor')
                validate_phase(req,r,b,phase,work);item['result']=ref(work/'phase-result.json')
        success=True
    except BaseException as exc:
        failure=dict(type=type(exc).__name__,message=str(exc));raise
    finally:
        for s,h in saved.items():signal.signal(s,h)
        unchanged=False
        try:checked(r);checked(l);recheck(r);unchanged=True
        finally:
            elapsed=time.monotonic()-start
            receipt=dict(schemaVersion=SCHEMA,status='GEOMETRY_ONLY_PG_PAIR' if success and unchanged and elapsed<=BOUNDS['wallSeconds'] else 'FAILED',request=r,lease=l,stageInput=req['stageInput'],runId=req['runId'],recipe=req['recipe'],commonLockSha256=req['commonLockSha256'],predecessor=req['predecessor'],branches=records,inputsUnchanged=unchanged,elapsedSeconds=elapsed,failure=failure,eligibleForFlow=False,eligibleForPpa=False)
            flow.write_new(out/'receipt.json',receipt)
    return ref(out/'receipt.json')


def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);r=receipt['request'];req=recheck(r)
    if req['stageInput']!=stage_input or checked(receipt_ref)!=Path(req['nativeRoot'])/'receipt.json':raise ValueError('fresh PG receipt ownership differs')
    if any(receipt.get(k)!=req[k] for k in ('stageInput','runId','recipe','commonLockSha256','predecessor')):raise ValueError('fresh PG run binding differs')
    if (receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='GEOMETRY_ONLY_PG_PAIR' or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False or set(receipt.get('branches',{}))!=set(proof.BRANCHES)
        or type(receipt.get('elapsedSeconds')) not in (int,float) or not math.isfinite(receipt['elapsedSeconds']) or not 0<=receipt['elapsedSeconds']<=BOUNDS['wallSeconds']):raise ValueError('completed fresh PG pair required')
    lease=read(receipt['lease'])
    if type(lease.get('cpu')) is not int or lease!=lease_shape(r,Path(req['nativeRoot']),lease['cpu']):raise ValueError('PG execution lease differs')
    branches={}
    for b in proof.BRANCHES:
        if set(receipt['branches'][b])!=set(PHASES):raise ValueError('all independent PG phases required')
        for phase in PHASES:
            item=receipt['branches'][b][phase];p=item['process'];work=Path(req['nativeRoot'])/b/phase
            if item['nativeLog']!=ref(work.parent/(phase+'.log')) or item['result']!=ref(work/'phase-result.json'):raise ValueError('PG process artifact ownership differs')
            if (type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid'] or p.get('argv')!=native_argv(req,r,b,phase,work) or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or proof.live_group_members(p['pgid'])
                or type(p.get('elapsedSeconds')) not in (int,float) or not math.isfinite(p['elapsedSeconds']) or not 0<=p['elapsedSeconds']<=CAPS[phase]+4):raise ValueError('PG phase execution/cleanup differs')
            actual=validate_phase(req,r,b,phase,work)
        branches[b]=dict(checkpoint=actual['checkpoint'],reservation=req['branches'][b]['reservation'],readback=actual['readback'],physical=actual['physical'])
    checked(r);checked(receipt_ref);checked(receipt['lease']);recheck(r)
    return dict(status='AUTHENTICATED_FRESH_GEOMETRY_PG_PAIR',request=r,receipt=receipt_ref,stageInput=stage_input,effective=req['effective'],common=req['common'],branches=branches,eligibleForFlow=False,eligibleForPpa=False)

if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='native' and len(args)==3:native(r,*args)
    else:raise ValueError('native request/hash branch phase output required')
