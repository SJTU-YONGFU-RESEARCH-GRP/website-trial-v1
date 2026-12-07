"""Current-run mapped graph -> R0 initial placement, stopping before CTS.

Host preparation never launches EDA. Native execution requires an exact allocation
and both branches use one fixed policy. No timing/PPA or body-distance admission.
"""
import ast
import json
import math
import os
import re
import signal
import subprocess
import time
from pathlib import Path

import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import fresh_branch_mapping_v1 as mapping
import physical_bringup_prepare as physical
import physical_bringup_placement as placement
import physical_bringup_native as construction
import tap_reservation_v2 as taps
import checked_tcl_eval_v1 as tcl
import common_eda_units_v1 as units
import fresh_interval_seed_v1 as interval_seed
from support_role_resolver import lef_blocks, one, NAME

SCHEMA = 'acg.fresh-initial-placement.v1'
POLICY = dict(schemaVersion=SCHEMA, floorplanUtilization=.30, aspectRatio=1,
    marginUm=1, rows='retain-r0-with-alternate-gap-v1', tap=taps.POLICY,
    initialization='fresh graph; no imported coordinates/checkpoint', seed=0,
    timingDriven=False, padding=0, maxDisplacementUm=[516,272],
    density='physical_bringup_placement.placement_density on actual retained rows',
    io=dict(horizontal='met3',vertical='met2'), cts=False, publishPpa=False,
    distanceQualification=False, intervalSeed=interval_seed.POLICY)
BOUNDS = dict(nativeSecondsPerCall=[300,300], cleanupSecondsPerCall=4,
              serialCalls=2, wallSeconds=660, threads=1, noRetry=True)


def references(value):
    if isinstance(value,dict):
        if set(value)=={'path','sha256'}:
            yield value
        else:
            for item in value.values(): yield from references(item)
    elif isinstance(value,list):
        for item in value: yield from references(item)


def sources():
    """Pin local import closure, including native kernels, without importing EDA."""
    pending=[Path(__file__).resolve()]; seen=set()
    while pending:
        path=pending.pop()
        if path in seen: continue
        seen.add(path)
        for node in ast.walk(ast.parse(path.read_text())):
            names=([x.name.split('.')[0] for x in node.names] if isinstance(node,ast.Import)
                   else [node.module.split('.')[0]] if isinstance(node,ast.ImportFrom) and node.module else [])
            for name in names:
                p=path.parent/(name+'.py')
                if p.is_file(): pending.append(p.resolve())
    return [proof.reference(p) for p in sorted(seen)]


def macro_signature(body):
    # Role annotations/comments may differ in an assembled LEF; no geometry,
    # pin, site, symmetry or CLASS difference is ignored.
    body=re.sub(r'#[^\n]*','',body)
    body=re.sub(r'(?im)^\s*PROPERTY\s+ACG_\w+\s+[^;]*;','',body)
    return re.sub(r'\s+',' ',body).strip()


def physical_spec(lef_ref, interface, module, contact_ref):
    macros=lef_blocks(proof.checked(lef_ref).read_text(),'MACRO')
    catalog=proof.read(contact_ref)
    if catalog.get('schemaVersion')!='acg.master-local-body-contact-catalog.v1':
        raise ValueError('source-based body contact catalog required')
    used={c['type'] for c in module['cells'].values() if c['type']!='$scopeinfo'}
    constant_bits={bit for c in module['cells'].values() for bits in c.get('connections',{}).values() for bit in bits if bit in ('0','1')}
    constant_bits|={bit for p in module['ports'].values() for bit in p['bits'] if bit in ('0','1')}
    used|={interface['ties'][bit]['master'] for bit in ('0','1')}
    used.add(interface['driver']['master'])
    selected={}; sites=set()
    for name in sorted(used):
        if name not in macros or name not in interface['masters']:
            raise ValueError('unknown selected mapped/tie master '+name)
        body=macros[name]; pg={}; signals={}
        for pin,p in lef_blocks(body,'PIN').items():
            uses=re.findall(r'(?im)^\s*USE\s+(\w+)\s*;',p)
            use=uses[0].upper() if len(uses)==1 else 'SIGNAL' if not uses else None
            if use in ('POWER','GROUND'): pg[pin]='VDD' if use=='POWER' else 'VSS'
            elif use in ('SIGNAL','CLOCK'):
                signals[pin]=one(r'(?im)^\s*DIRECTION\s+(\w+)\s*;',p,name+' direction').lower()
            else: raise ValueError('unknown/ambiguous pin USE')
        if set(pg.values())!={'VDD','VSS'} or signals!=interface['masters'][name]:
            raise ValueError('selected typed PG/signal interface differs '+name)
        size=one(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;',body,name+' size')
        if any(not math.isfinite(float(v)) or float(v)<=0 for v in size): raise ValueError('positive finite master dimensions required')
        site=one(rf'(?im)^\s*SITE\s+({NAME})\s*;',body,name+' site');sites.add(site)
        source=catalog.get('masters',{}).get(name)
        if source is None: raise ValueError('body contact inventory unavailable for actual mapped master '+name)
        for key in ('sourceGds','lef'):
            proof.checked(source[key])
        if source.get('frameEvidence') is not None: proof.checked(source['frameEvidence'])
        origin=lef_blocks(proof.checked(source['lef']).read_text(),'MACRO').get(name)
        if origin is None or macro_signature(origin)!=macro_signature(body):
            raise ValueError('selected macro differs from source-bound contact geometry '+name)
        selected[name]=dict(master=name,pins={p:p for p in signals},pg=pg,site=site,sizeUm=list(map(float,size)))
    if len(sites)!=1: raise ValueError('mapped/tie masters require one actual selected site')
    mode=taps.provider_mode(catalog,sorted(used))
    candidates=sorted(n for n,b in macros.items() if re.search(r'(?im)^\s*CLASS\s+CORE\s+WELLTAP\s*;',b)
        and re.search(r'(?im)^\s*SITE\s+'+re.escape(next(iter(sites)))+r'\s*;',b))
    if mode=='external' and len(candidates)!=1: raise ValueError('external provider requires unique selected-site CORE WELLTAP')
    master_spec=dict(selected)
    if mode=='external':
        name=candidates[0];body=macros[name];pg={}
        for pin,p in lef_blocks(body,'PIN').items():
            use=one(r'(?im)^\s*USE\s+(\w+)\s*;',p,name+' tap pin USE').upper()
            if use not in ('POWER','GROUND'): raise ValueError('external tap has non-PG terminal')
            pg[pin]='VDD' if use=='POWER' else 'VSS'
        if set(pg.values())!={'VDD','VSS'}: raise ValueError('external tap requires both typed supplies')
        size=list(map(float,one(r'(?im)^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;',body,name+' tap size')))
        if any(not math.isfinite(v) or v<=0 for v in size): raise ValueError('positive finite tap dimensions required')
        master_spec[name]=dict(master=name,pins={},pg=pg,site=next(iter(sites)),sizeUm=size)
    tie_roles={role:[dict(cell=interface['ties'][bit]['master'],pin=interface['ties'][bit]['output'])]
               for bit,role in (('0','tie_low'),('1','tie_high'))}
    d=interface['driver'];roles=dict(tie_roles,resize_buffer=[dict(cell=d['master'],pin=d['output'])],
        cts_buffer=[dict(cell=d['master'],pin=d['output'])],well_tap=[dict(cell=candidates[0])] if mode=='external' else [])
    return dict(mapping=selected, masterSpec=master_spec, site=next(iter(sites)), roles=roles,
        allowedMasters=sorted(used|({candidates[0]} if mode=='external' else set())),
        providerMode=mode,tapMaster=candidates[0] if mode=='external' else '',constantBits=sorted(constant_bits))


def context(stage_input_ref):
    item=proof.read(stage_input_ref); run,recipe,root=flow.context(item['run'])
    previous=flow.predecessor(item['run'],'initial-placement')
    if item!=flow.identity(item['run'],'initial-placement',previous): raise ValueError('current-run placement identity/predecessor differs')
    stage=flow.stage_path(root,'initial-placement')
    if proof.checked(stage_input_ref)!=stage/'stage-input.json': raise ValueError('placement input outside current-run stage')
    prior=proof.read(previous)
    effective,branches=mapping.verify(prior['producerRequest'],prior['producerReceipt'])
    return item,recipe,stage,effective,branches


@proof.stage_verifier('initial-placement')
def derived(stage_input_ref):
    item,recipe,stage,mapped,branches=context(stage_input_ref)
    support=proof.read(recipe['common']['physicalSupport'])
    if not {'schemaVersion','contactCatalog'}<=set(support) or set(support)-{'schemaVersion','contactCatalog','export','ppa'} or support['schemaVersion']!='acg.fresh-physical-support.v1':
        raise ValueError('exact common physical support source required')
    proof.checked(support['contactCatalog'])
    for key in ('export','ppa'):
        if key in support:proof.checked(support[key])
    out={}
    for b in proof.BRANCHES:
        branch=branches[b]; selected=recipe['branches'][b]
        model=proof.read(branch['mappedJson']); module=physical.mapped_module(json.dumps(model).encode(),recipe['common']['top'])
        interface=mapped['branches'][b]['interface']
        spec=physical_spec(selected['lef'],interface,module,support['contactCatalog'])
        out[b]=dict(mappedJson=branch['mappedJson'],mappedVerilog=branch['mappedVerilog'],
            library=selected['liberty'],lefs=[selected['lef']],additionalLefs=[],
            interface=interface,spec=spec,portSignature=mapping.port_signature(module))
    return dict(schemaVersion=SCHEMA,stageInput=stage_input_ref,run=item['run'],
        runId=item['runId'],commonLockSha256=item['commonLockSha256'],predecessor=item['predecessor'],
        policy=POLICY,bounds=BOUNDS,common=recipe['common'],contactCatalog=support['contactCatalog'],
        openroad=proof.toolchain_openroad(recipe['common']),branches=out,
        nativeRoot=str(stage/'native'),sources=sources(),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input_ref,output):
    value=derived(stage_input_ref);folder=Path(output)
    if folder!=Path(value['nativeRoot']).parent/'prepared' or folder.resolve()!=folder: raise ValueError('exclusive current-run prepared directory required')
    folder.mkdir(exist_ok=False)
    return flow.write_new(folder/'request.json',value)


@proof.stage_verifier('initial-placement')
def recheck(request_ref):
    value=proof.read(request_ref)
    if value!=derived(value['stageInput']): raise ValueError('fresh placement source/policy/input changed')
    if proof.checked(request_ref)!=Path(value['nativeRoot']).parent/'prepared/request.json': raise ValueError('placement request outside current run')
    return value


def free_rows(rows,insertions):
    """Tap-occupied exact intervals become packing bins, not imaginary free area."""
    out=[]
    for row in rows:
        x0,y0,x1,y1=row['bbox'];cursor=x0
        occupied=sorted(i['bbox'] for i in insertions if i['bbox'][1]==y0)
        for a,b,c,d in occupied:
            if b!=y0 or d!=y1 or a<cursor or c>x1: raise ValueError('tap overlap/outside retained row')
            if cursor<a: out.append(dict(row,bbox=[cursor,y0,a,y1]))
            cursor=c
        if cursor<x1: out.append(dict(row,bbox=[cursor,y0,x1,y1]))
    if len(insertions)!=sum(any(i['bbox'][1]==r['bbox'][1] for r in rows) for i in insertions): raise ValueError('tap outside rows')
    return out


def native_argv(request_ref,branch,output):
    request=proof.read(request_ref)
    return [request['openroad']['path'],'-no_init','-exit','-threads','1','-python',str(Path(__file__).resolve()),
            '--native',request_ref['path'],request_ref['sha256'],branch,str(output)]


def lease_shape(request_ref,output,cpu):
    return dict(schemaVersion='acg.scheduler.allocation.v1',request=request_ref,outputDir=str(output),
        cpu=cpu,assignedCpu=cpu,threads=1,wallSeconds=BOUNDS['wallSeconds'],serialCalls=2,
        nativeSecondsPerCall=BOUNDS['nativeSecondsPerCall'],cleanupSecondsPerCall=4,noRetry=True,libraryAdmission=False)


def execute(request_ref,lease_ref,exclusive_output):
    request=recheck(request_ref);lease=proof.read(lease_ref);output=Path(exclusive_output)
    if type(lease.get('cpu')) is not int or lease!=lease_shape(request_ref,output,lease['cpu']): raise ValueError('exact placement allocation required')
    if output!=Path(request['nativeRoot']) or output.resolve()!=output: raise ValueError('current-run native output required')
    if os.sched_getaffinity(0)!={lease['cpu']}: raise ValueError('singleton allocated CPU affinity required')
    output.mkdir(exist_ok=False);records={};start=time.monotonic()
    def cancel(signum,frame): raise KeyboardInterrupt('fresh placement cancelled')
    saved={s:signal.getsignal(s) for s in (signal.SIGINT,signal.SIGTERM)}
    for s in saved:signal.signal(s,cancel)
    try:
        for b in proof.BRANCHES:
            recheck(request_ref);proof.checked(lease_ref);p=None;code=None;empty=False;t0=time.monotonic()
            branch=output/b;argv=native_argv(request_ref,b,branch)
            env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','LANG','LC_ALL')}
            env.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',PYTHONNOUSERSITE='1')
            try:
                with (output/(b+'.log')).open('xb') as log:
                    mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                    try:
                        p=subprocess.Popen(argv,stdout=log,stderr=subprocess.STDOUT,env=env,start_new_session=True)
                        flow.write_new(output/(b+'-process.json'),dict(pid=p.pid,pgid=p.pid,argv=argv))
                    finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                    code=p.wait(timeout=min(300,BOUNDS['wallSeconds']-(time.monotonic()-start)-4))
            finally:
                mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(saved))
                for signum in saved: signal.signal(signum,signal.SIG_IGN)
                if p is not None:
                    for sig in (signal.SIGTERM,signal.SIGKILL):
                        try:os.killpg(p.pid,sig)
                        except ProcessLookupError:pass
                        try:p.wait(timeout=2)
                        except subprocess.TimeoutExpired:pass
                    empty=not proof.live_group_members(p.pid)
                    records[b]=dict(process=dict(pid=p.pid,pgid=p.pid,argv=argv,exitCode=code,
                        groupAbsent=empty,liveMembers=proof.live_group_members(p.pid),elapsedSeconds=time.monotonic()-t0),
                        nativeLog=proof.reference(output/(b+'.log')))
                signal.pthread_sigmask(signal.SIG_SETMASK,mask)
                for signum in saved: signal.signal(signum,cancel)
            if code!=0 or not empty: raise RuntimeError('initial placement failed; no successor/retry')
            records[b]['result']=proof.reference(branch/'result.json')
    finally:
        for s,h in saved.items():signal.signal(s,h)
        flow.write_new(output/'receipt.json',dict(schemaVersion=SCHEMA,request=request_ref,lease=lease_ref,
            status='PLACED_PAIR' if len(records)==2 and all(x.get('result') for x in records.values()) else 'FAILED',
            branches=records,elapsedSeconds=time.monotonic()-start,eligibleForFlow=False,eligibleForPpa=False))
    return proof.reference(output/'receipt.json')


def native(request_ref,branch,output):
    """One installed OpenROAD process; no CTS/repair/resizer command exists here."""
    import odb
    from openroad import Tech, Design
    request=recheck(request_ref)
    if branch not in proof.BRANCHES: raise ValueError('unknown branch')
    output=Path(output)
    if output!=Path(request['nativeRoot'])/branch: raise ValueError('native branch output differs')
    output.mkdir(exist_ok=False);spec=request['branches'][branch]['spec'];common=request['common']
    tech=Tech();tech.readLef(proof.checked(common['technologyLef']).as_posix())
    staged=construction.stage_lefs(request['branches'][branch]['lefs'],output)
    for item in staged: tech.readLef(item['staged']['path'])
    design=Design(tech);tech.readLiberty(request['branches'][branch]['library']['path'])
    evaluation=0;phases=[]
    def command(script):
        nonlocal evaluation
        evaluation+=1;t0=time.monotonic()
        try:return tcl.evaluate(design,script,output/('tcl-%03d.json'%evaluation))
        finally:phases.append(dict(index=evaluation,elapsedSeconds=time.monotonic()-t0,script=script))
    top=mapping.ident(common['top']);empty=output/'empty.v';empty.write_text('module '+top+'(); endmodule\n')
    command('read_verilog {'+str(empty)+'}\nlink_design '+top)
    block=design.getBlock();database=tech.getDB();dbu=database.getTech().getDbUnitsPerMicron()
    module=physical.mapped_module(proof.checked(request['branches'][branch]['mappedJson']).read_bytes(),top)
    masters={m.getName():m for lib in database.getLibs() for m in lib.getMasters()}
    if len(masters)!=sum(len(lib.getMasters()) for lib in database.getLibs()): raise ValueError('duplicate loaded master')
    nets={}
    def net(bit):
        if not (type(bit) is int and bit>=0) and bit not in ('0','1'): raise ValueError('unsupported graph bit')
        if bit not in nets: nets[bit]=odb.dbNet.create(block,'n_'+str(bit))
        return nets[bit]
    for pg,kind in (('VDD','POWER'),('VSS','GROUND')):
        n=odb.dbNet.create(block,pg);n.setSigType(kind);n.setSpecial();nets[pg]=n
    for name,p in module['ports'].items():
        for i,bit in enumerate(p['bits']):
            index=p.get('offset',0)+(len(p['bits'])-1-i if p.get('upto',0) else i)
            term=odb.dbBTerm.create(net(bit),name if len(p['bits'])==1 else name+'['+str(index)+']')
            term.setIoType(p['direction'].upper())
    def instance(name,master,signals):
        if master not in spec['mapping']: raise ValueError('undeclared graph master')
        m=masters[master];entry=spec['mapping'][master]
        actual={t.getName():('VDD' if str(t.getSigType())=='POWER' else 'VSS')
                for t in m.getMTerms() if str(t.getSigType()) in ('POWER','GROUND')}
        if actual!=entry['pg']: raise ValueError('native typed PG/body terminals differ')
        inst=odb.dbInst.create(block,m,name)
        for pin,n in {**signals,**{p:nets[n] for p,n in entry['pg'].items()}}.items():
            it=inst.findITerm(pin)
            if it is None: raise ValueError('native missing selected pin')
            it.connect(n)
        for it in inst.getITerms():
            if it.getNet() is None:
                if str(it.getMTerm().getIoType())!='OUTPUT': raise ValueError('unconnected native input')
                it.connect(odb.dbNet.create(block,'unused_'+name+'_'+it.getMTerm().getName()))
        return inst
    for i,(name,cell) in enumerate(module['cells'].items()):
        if cell['type']=='$scopeinfo':continue
        instance('mapped_'+str(i),cell['type'],{p:net(bits[0]) for p,bits in cell['connections'].items()})
    for bit in spec['constantBits']:
        role=spec['roles']['tie_low' if bit=='0' else 'tie_high'][0]
        instance('constant_'+bit,role['cell'],{role['pin']:net(bit)})
    expected_signals=taps.signal_identity(block)
    site_objects=[s for lib in database.getLibs() for s in lib.getSites() if s.getName()==spec['site']]
    if len(site_objects)!=1: raise ValueError('unique native selected site required')
    sw,sh=site_objects[0].getWidth(),site_objects[0].getHeight();area=0
    for i in block.getInsts():
        m=i.getMaster()
        if m.getSite().getName()!=spec['site'] or m.getWidth()%sw or m.getHeight()!=sh: raise ValueError('native selected site grid/height differs')
        area+=m.getWidth()*m.getHeight()
    import repaired_area_floorplan_v3 as floorplan
    fp=floorplan.floorplan(area,sw,sh,dbu)
    command(fp['commandPrefix']+'{'+spec['site']+'}')
    row_filter=placement.retain_r0_rows(block)
    command('source {'+common['tracks']['path']+'}')
    reservation=taps.prepare_native(block,database,proof.read(request['contactCatalog']),sorted(spec['mapping']),spec['tapMaster'])
    if reservation['providerMode']!=spec['providerMode']: raise ValueError('native provider mode differs')
    reservation['actualTapMaster']=taps.native_master(database,spec['tapMaster']) if spec['providerMode']=='external' else None
    flow.write_new(output/'reservation.json',reservation)
    graph=placement.connectivity(block)
    if taps.signal_identity(block)!=expected_signals: raise ValueError('floorplan/taps changed mapped signal graph')
    rows,instances,core=placement.geometry(block)
    inserted=[] if reservation['plan'] is None else reservation['plan']['insertions']
    names={i['name'] for i in inserted}
    packing=placement.capacity(free_rows(rows,inserted),[i for i in instances if i['name'] not in names])
    total=sum((r['bbox'][2]-r['bbox'][0])*(r['bbox'][3]-r['bbox'][1]) for r in rows)
    occupied=sum((i['bbox'][2]-i['bbox'][0])*(i['bbox'][3]-i['bbox'][1]) for i in instances)
    command(units.normalize_tcl('ACG_COMMON_BEFORE_RC'))
    command('source {'+common['rc']['path']+'}\n'+units.units_tcl('ACG_COMMON_AFTER_SOURCE')+'\n'+units.rc_tcl('ACG_COMMON_AFTER_SOURCE'))
    lower=float(command('gpl::get_global_placement_uniform_density -pad_left 0 -pad_right 0'))
    density=placement.placement_density(lower,occupied/total)
    command('place_pins -hor_layers met3 -ver_layers met2')
    command('global_placement -density '+format(density,'.12g')+' -pad_left 0 -pad_right 0 -random_seed 0 -force_center_initial_place')
    design.writeDb(str(output/'global.odb'));design.writeDef(str(output/'global.def'))
    seed_record=interval_seed.apply(block)
    flow.write_new(output/'interval-seed.json',seed_record)
    command('check_placement -verbose')
    command('set_placement_padding -global -left 0 -right 0\ndetailed_placement -use_diamond_legalizer -max_displacement {516 272}\ncheck_placement -verbose')
    if placement.connectivity(block)!=graph: raise ValueError('placement changed exact graph/PG inventory')
    if reservation['plan'] is not None:taps.audit_reservation(block,reservation['plan'])
    rows,instances,core=placement.geometry(block);audit=placement.audit_geometry(rows,instances,core)
    interval_seed.verify_final(seed_record,interval_seed.snapshot(block)['instances'])
    io=placement.audit_io(block,{'signal':len(block.getBTerms()),'pg':0})
    command(units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'))
    design.writeDb(str(output/'placed.odb'));design.writeDef(str(output/'placed.def'))
    # Reopen the actual serialized DB before sealing its geometry and graph.
    fresh_tech=Tech();fresh=Design(fresh_tech);fresh.readDb(str(output/'placed.odb'));reopened=fresh.getBlock()
    if placement.connectivity(reopened)!=graph or placement.geometry(reopened)!=(rows,instances,core): raise ValueError('serialized placement readback differs')
    if reservation['plan'] is not None:taps.audit_reservation(reopened,reservation['plan'])
    tcl.evaluate(fresh,'check_placement -verbose',output/'reopen-check.json')
    tracks=floorplan.track_inventory(block,database.getTech())
    if not tracks: raise ValueError('actual track grids missing')
    flow.write_new(output/'geometry.json',dict(dbuPerUm=dbu,rows=rows,instances=instances,core=core,tracks=tracks,
        graph=graph,signalGraphDigest=expected_signals,ports=graph['ports'] if isinstance(graph,dict) else None))
    flow.write_new(output/'phases.json',phases)
    recheck(request_ref)
    flow.write_new(output/'result.json',dict(schemaVersion=SCHEMA,request=request_ref,branch=branch,status='PLACED',
        placedCheckpoint=proof.reference(output/'placed.odb'),placedDef=proof.reference(output/'placed.def'),
        globalCheckpoint=proof.reference(output/'global.odb'),globalDef=proof.reference(output/'global.def'),
        intervalSeed=proof.reference(output/'interval-seed.json'),reopenCheck=proof.reference(output/'reopen-check.json'),
        geometry=proof.reference(output/'geometry.json'),reservation=proof.reference(output/'reservation.json'),
        phases=proof.reference(output/'phases.json'),stagedLefs=staged,dbuPerUm=dbu,
        graphDigest=proof.digest(graph),audit=audit,io=io,rowFilter=row_filter,packing=packing,density=density,
        libraryLoaded=request['branches'][branch]['library'],timingConstraintsApplied=False,cts=False,
        eligibleForFlow=False,eligibleForPpa=False))


@proof.stage_verifier('initial-placement')
def verify(stage_input_ref,receipt_ref):
    """Authenticate current stage edge, native artifacts and actual pair cleanup."""
    value=proof.read(receipt_ref);request_ref=value['request'];request=recheck(request_ref)
    if request['stageInput']!=stage_input_ref or proof.checked(receipt_ref)!=Path(request['nativeRoot'])/'receipt.json': raise ValueError('cross-run placement receipt')
    if value.get('schemaVersion')!=SCHEMA or value.get('status')!='PLACED_PAIR' or set(value.get('branches',{}))!=set(proof.BRANCHES): raise ValueError('both actual placed branches required')
    lease=proof.read(value['lease'])
    if type(lease.get('cpu')) is not int or lease!=lease_shape(request_ref,request['nativeRoot'],lease['cpu']): raise ValueError('placement lease differs')
    branches={}
    for b in proof.BRANCHES:
        item=value['branches'][b];proc=item['process'];root=Path(request['nativeRoot'])/b
        if (proc.get('argv')!=native_argv(request_ref,b,root) or proc.get('exitCode')!=0
            or type(proc.get('pid')) is not int or proc['pid']<=0 or proc.get('pgid')!=proc['pid']
            or proc.get('groupAbsent') is not True or proc.get('liveMembers')!=[]
            or proof.live_group_members(proc['pgid'])): raise ValueError('actual native placement/process cleanup incomplete')
        result=proof.read(item['result'])
        if proof.checked(item['result'])!=root/'result.json' or result.get('request')!=request_ref or result.get('branch')!=b or result.get('status')!='PLACED' or result.get('cts') is not False: raise ValueError('native placement result identity differs')
        if result.get('eligibleForFlow') is not False or result.get('eligibleForPpa') is not False: raise ValueError('placement cannot establish eligibility')
        for r in references(result):proof.checked(r)
        for key,name in (('placedCheckpoint','placed.odb'),('placedDef','placed.def'),('geometry','geometry.json'),('reservation','reservation.json')):
            if proof.checked(result[key])!=root/name: raise ValueError('checkpoint injection outside native stage')
        units.verify(proof.checked(item['nativeLog']).read_text())
        geometry=proof.read(result['geometry'])
        if proof.digest(geometry['graph'])!=result['graphDigest'] or placement.audit_geometry(geometry['rows'],geometry['instances'],geometry['core'])!=result['audit']: raise ValueError('sealed placement geometry/graph differs')
        seed_record=proof.read(result['intervalSeed'])
        if proof.checked(result['intervalSeed'])!=root/'interval-seed.json':raise ValueError('seed outside current native stage')
        masters={row[0]:row[1] for row in geometry['graph']['instances']}
        interval_seed.verify_final(seed_record,[dict(i,master=masters[i['name']]) for i in geometry['instances']])
        reopen_check=proof.read(result['reopenCheck'])
        if proof.checked(result['reopenCheck'])!=root/'reopen-check.json' or reopen_check.get('returnCode')!=0:raise ValueError('reopen native checker did not pass')
        branches[b]=dict(result,library=request['branches'][b]['library'])
    recheck(request_ref);proof.checked(receipt_ref)
    return request,branches


@proof.stage_verifier('initial-placement')
def repair_inputs(request_ref,receipt_ref):
    request=recheck(request_ref);_,branches=verify(request['stageInput'],receipt_ref)
    out={}
    for b in proof.BRANCHES:
        spec=request['branches'][b]['spec'];result=branches[b]
        out[b]=dict(placedCheckpoint=result['placedCheckpoint'],reservation=result['reservation'],
            library=request['branches'][b]['library'],lefs=request['branches'][b]['lefs'],additionalLefs=[],
            roles=spec['roles'],allowedMasters=spec['allowedMasters'],masterSpec=spec['masterSpec'],
            manifest=dict(renderedSdc=request['common']['sdc']))
        d=request['branches'][b]['interface']['driver']
        out[b]['roles']=dict(out[b]['roles'],cts_buffer=[d['master'],d['output']])
    return dict(openroad=request['openroad'],setRC=request['common']['rc'],branches=out)


if __name__=='__main__':
    import sys
    if len(sys.argv)!=6 or sys.argv[1]!='--native': raise SystemExit('native invocation only through exact allocated producer')
    native(dict(path=sys.argv[2],sha256=sys.argv[3]),sys.argv[4],sys.argv[5])
