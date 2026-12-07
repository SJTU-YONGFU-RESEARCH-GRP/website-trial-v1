"""Current-run paired CTS with source-derived scoped activity; no admission.

The old scoped-policy envelope is accepted for its exact POLICY semantics only.
Its old mapped/sourceMapping/branches inventories are not fresh-run authority.
"""
import copy,json,math,os,re,time
from pathlib import Path
import fresh_repaired_area_placement_v1 as placed
import paired_stage_provenance_v1 as proof
import paired_staged_flow_v1 as flow
import cts_checkpoint_v2 as cts
import fresh_native_lifecycle_v1 as fresh_lifecycle
import common_eda_units_v1 as units
import scoped_async_runtime_v1 as scoped
import scoped_async_operation_v1 as operation
import scoped_activity_reset_v2 as reset
import tap_scoped_activity_v1 as tap_activity
import tap_reserved_cts_v4 as tap_cts
from support_role_resolver import lib_groups
read,checked,ref,digest=proof.read,proof.checked,proof.reference,proof.digest
SCHEMA='acg.fresh-cts.v1'
BOUNDS=dict(branchNativeSeconds=900,cleanupSeconds=4,serialCalls=2,wallSeconds=2100,threads=1,noRetry=True)
POLICY=dict(schemaVersion=SCHEMA,clock='same exact SDC; propagated after CTS',
    sinkClustering=True,sinkClusteringSize=20,sinkClusteringMaxDiameter=50,
    repairClockNets=True,diamondMaxDisplacementUm=[516,272],orientation='R0',
    inputTransitionNs=.1,clockTransitionNs=.1,maxTransitionNs=.5,maxCapacitancePf=.04,maxFanout=20,activity='exact scoped async-inactive semantics; fresh Lib/netlist-derived records',
    units='actual current placement producer readbacks and current CTS readback',
    checkpoint='serialize/reopen structural CTS before scoped activity/reporting',
    eligibleForFlow=False,eligibleForPpa=False)


def closure():
    import ast
    pending=[Path(__file__).resolve()];seen=set();root=Path(__file__).parent
    while pending:
        p=pending.pop().resolve()
        if p in seen:continue
        seen.add(p)
        for n in ast.walk(ast.parse(p.read_text())):
            names=[a.name.split('.')[0] for a in n.names] if isinstance(n,ast.Import) else [n.module.split('.')[0]] if isinstance(n,ast.ImportFrom) and n.module else []
            pending.extend(root/(name+'.py') for name in names if (root/(name+'.py')).is_file() and (root/(name+'.py')).resolve() not in seen)
    return [ref(p) for p in sorted(seen)]


def activity_reservation(reservation,master_spec):
    """Render-only selected-source view; never rewrite the native tap ledger."""
    view=copy.deepcopy(reservation)
    plan=view.get('plan')
    if plan is None:return view
    entries=plan.get('insertions')
    if not isinstance(entries,list) or not entries:raise ValueError('nonempty actual tap ledger required')
    names={entry.get('master') for entry in entries}
    if len(names)!=1:raise ValueError('one selected external tap master required')
    name=next(iter(names));spec=master_spec.get(name)
    if not isinstance(spec,dict) or spec.get('pins') not in ({},[]):raise ValueError('selected PG-only tap source required')
    pg=spec.get('pg')
    if not isinstance(pg,dict) or set(pg.values())!={'VDD','VSS'}:raise ValueError('selected typed tap supplies required')
    if any(entry.get('pg')!=pg for entry in entries):raise ValueError('actual ledger differs from selected tap PG source')
    actual=view.get('actualTapMaster')
    if actual is not None and (actual.get('name')!=name or actual.get('pg')!=pg):raise ValueError('retained actual tap master differs')
    view['actualTapMaster']=dict(name=name,pg=copy.deepcopy(pg))
    return view


def policy_semantics(activity_ref,case_ref):
    data=read(activity_ref);case=read(case_ref)
    if set(data)=={'schemaVersion','policy'} and data['schemaVersion']=='acg.fresh-scoped-activity.v1':pass
    elif set(data)=={'schema','policy','sourceMapping','mapped','baseSdc','branches','helpers'} and data['schema']=='acg.scoped-async-runtime-policy.v1':pass
    else:raise ValueError('unsupported shared activity envelope')
    if json.dumps(data['policy'],sort_keys=True,separators=(',',':'))!=json.dumps(operation.POLICY,sort_keys=True,separators=(',',':')):raise ValueError('unsupported shared activity semantics')
    if case!={'schemaVersion':'acg.fresh-case.v1','port':'rst_ni','value':1} or type(case['value']) is not int:
        raise ValueError('exact shared rst_ni inactive case required')
    return dict(policy=copy.deepcopy(operation.POLICY),activity=activity_ref,case=case_ref)


def attributes(body,kind):
    groups=re.findall(r'\b'+re.escape(kind)+r'\s*\([^)]*\)\s*\{([^{}]*)\}',body)
    if len(groups)!=1:raise ValueError('one simple sequential group required')
    text=groups[0]
    pairs=re.findall(r'\b([a-z_]+)\s*:\s*"([^"]*)"\s*;',text)
    attrs=dict(pairs)
    if len(attrs)!=len(pairs) or re.sub(r'\b[a-z_]+\s*:\s*"[^"]*"\s*;','',text).strip():
        raise ValueError('unsupported sequential attributes')
    return attrs


def activity_report(liberty,module,semantics):
    cells=lib_groups(re.sub(r'/\*[\s\S]*?\*/|//[^\n]*',' ',checked(liberty).read_text()),'cell')
    catalog={};masters={}
    for name,body in cells.items():
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',name):raise ValueError('unsafe master')
        sequential=bool(re.search(r'\b(?:ff|latch|statetable|ff_bank|latch_bank)\s*\(',body))
        catalog[name]='unsupported-sequential' if sequential else 'combinational'
        try:
            if re.search(r'\bff\s*\(',body):
                if re.search(r'\b(?:latch|statetable|ff_bank|latch_bank)\s*\(',body):raise ValueError('mixed sequential semantics')
                attrs=attributes(body,'ff');controls=set(attrs)&{'clear','preset'}
                if len(controls)!=1 or set(attrs)!={'clocked_on','next_state',*controls}:raise ValueError('complex FF')
                control=attrs[next(iter(controls))]
                if not re.fullmatch(r'![A-Za-z_][A-Za-z0-9_$]*',control):raise ValueError('active-low scalar control required')
                pins=lib_groups(body,'pin');pin=control[1:]
                for value in (attrs['clocked_on'],attrs['next_state'],pin):
                    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',value) or value not in pins or not re.search(r'\bdirection\s*:\s*"?input"?\s*;',pins[value]):raise ValueError('missing sequential input')
                catalog[name]='async-ff';masters[name]={'pin':pin}
            elif re.search(r'\blatch\s*\(',body):
                attrs=attributes(body,'latch')
                if set(attrs)!={'data_in','enable'} or not re.fullmatch(r'![A-Za-z_][A-Za-z0-9_$]*',attrs['enable']):raise ValueError('unsupported latch')
                pins=lib_groups(body,'pin')
                if any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',p) or p not in pins or not re.search(r'\bdirection\s*:\s*"?input"?\s*;',pins[p]) for p in (attrs['data_in'],attrs['enable'][1:])):raise ValueError('missing latch input')
                catalog[name]='negative-latch'
        except ValueError:pass  # Unused unsupported cells are harmless; actual instances fail below.
    port=module.get('ports',{}).get('rst_ni')
    if not port or port.get('direction')!='input' or len(port.get('bits',[]))!=1 or type(port['bits'][0]) is not int:
        raise ValueError('one actual scalar reset input required')
    records=[];used={}
    for index,(name,cell) in enumerate(module['cells'].items()):
        master=cell['type']
        if master=='$scopeinfo':continue
        kind=catalog.get(master)
        if kind not in ('combinational','negative-latch','async-ff'):raise ValueError('unsupported actual sequential master '+master)
        used[master]=kind
        if kind=='async-ff':
            pin=masters[master]['pin'];bits=cell['connections'].get(pin)
            if bits not in ([port['bits'][0]],['1']):raise ValueError('async input not direct reset/literal high')
            records.append(dict(instance='mapped_'+str(index),master=master,asyncPin=pin))
    if not records:raise ValueError('no actual async FF records')
    # Include all combinational cells because CTS may select a permitted buffer;
    # unknown sequential cells remain explicitly unsupported in actual discovery.
    return dict(policy=semantics['policy'],policyRef=semantics['activity'],
        policyDigest=digest(semantics),masters={m:masters[m] for m in used if used[m]=='async-ff'},
        catalog=catalog,records=records,selectedLiberty=liberty,kind=scoped.KIND,
        fullAsyncModeAvailable=False,waveformCorrelationProven=False)


def activity_readback(text,report):
    actual=scoped.readback(text,report)
    expected={r['instance']:(r['master'],r['asyncPin']) for r in report['records']}
    found={r['instance']:(r['master'],r['asyncPin']) for r in actual['actualGraphInstances']}
    if found!=expected:raise ValueError('actual async graph differs from fresh mapped records')
    return actual


def predecessor(stage_input):
    intent=read(stage_input);run,recipe,root=flow.context(intent['run'])
    prior=flow.predecessor(intent['run'],'cts')
    if intent!=flow.identity(intent['run'],'cts',prior) or checked(stage_input)!=flow.stage_path(root,'cts')/'stage-input.json':raise ValueError('fresh CTS identity differs')
    edge=flow.verify_stage(intent['run'],'placement')
    if edge!=read(prior):raise ValueError('current placement edge differs')
    request=read(edge['producerRequest']);pair=placed.verify(request['stageInput'],edge['producerReceipt'])
    mapped=flow.verify_stage(intent['run'],'rtl-map')
    return intent,run,recipe,root,pair,mapped


def checked_floorplan_reservation(root, branch, reservation):
    expected = flow.stage_path(root, 'floorplan') / 'native' / branch / 'reservation.json'
    if proof.owned(reservation, expected.parent) != expected:
        raise ValueError('reservation is not the current branch floorplan artifact')


@proof.stage_verifier('cts')
def derived(stage_input):
    intent,run,recipe,root,pair,mapped=predecessor(stage_input)
    if pair.get('status')!='AUTHENTICATED_FRESH_STRUCTURAL_PLACEMENT_PAIR':raise ValueError('fresh legal placement pair required')
    semantics=policy_semantics(recipe['common']['activity'],recipe['common']['case'])
    sdc=checked(recipe['common']['sdc']).read_text()
    if re.search(r'\b(?:set_case_analysis|set_logic_\w+)\b',sdc):raise ValueError('base SDC hides case assumptions')
    effective=copy.deepcopy(pair['effective']);placed.floor.insertion.validate_effective(effective,recipe,root)
    branches={};placement_receipt=read(pair['receipt'])
    for b in proof.BRANCHES:
        actual=pair['branches'][b];item=placement_receipt['branches'][b]
        if actual.get('legalPlacement') is not True or read(item['result'])!=actual:raise ValueError('actual legal placement required')
        for key in ('checkpoint','after'):proof.owned(actual[key],flow.stage_path(root,'placement')/'native'/(b+'-place'))
        checked_floorplan_reservation(root,b,actual['reservation'])
        text=checked(item['nativeLog']).read_text();observation=units.verify(text)
        if placed.floor.canonical(observation)!=placed.floor.canonical(item['commandUnitsReadback']):raise ValueError('current exact-Lib placement units differ')
        model_ref=mapped['branches'][b]['mappedJson'];module=read(model_ref)['modules'][recipe['common']['top']]
        report=activity_report(effective['branches'][b]['library'],module,semantics)
        reservation=read(actual['reservation'])
        branches[b]=dict(checkpoint=actual['checkpoint'],reservation=actual['reservation'],after=actual['after'],
            placementResult=item['result'],mappedJson=model_ref,activityReport=report,
            unitEvidence=dict(producerRequest=pair['request'],producerReceipt=pair['receipt'],result=item['result'],nativeLog=item['nativeLog'],library=effective['branches'][b]['library'],observation=observation))
        activity_reservation(reservation,effective['branches'][b]['masterSpec'])
    return dict(schemaVersion=SCHEMA,status='PREPARED_FRESH_CTS',stageInput=stage_input,run=intent['run'],runId=run['runId'],recipe=run['recipe'],commonLockSha256=run['commonLockSha256'],predecessor=intent['predecessor'],placementRequest=pair['request'],placementReceipt=pair['receipt'],effective=effective,common=recipe['common'],branches=branches,semantics=semantics,openroad=effective['openroad'],policy=POLICY,policyDigest=digest(POLICY),bounds=BOUNDS,source=ref(__file__),sources=closure(),nativeRoot=str(flow.stage_path(root,'cts')/'native'),eligibleForFlow=False,eligibleForPpa=False)


def prepare(stage_input,output):
    req=derived(stage_input)
    if Path(output)!=Path(req['nativeRoot']).parent/'prepared'/'request.json':raise ValueError('exclusive CTS request path differs')
    Path(output).parent.mkdir(exist_ok=False);flow.write_new(output,req);return ref(output)


@proof.stage_verifier('cts')
def recheck(req,deep=True):
    if deep:
        if req!=derived(req['stageInput']):raise ValueError('fresh CTS source/predecessor differs')
    else:
        if req.get('schemaVersion')!=SCHEMA or req.get('policy')!=POLICY or req.get('bounds')!=BOUNDS or req.get('policyDigest')!=digest(POLICY) or req.get('source')!=ref(__file__) or req.get('sources')!=closure():raise ValueError('sealed CTS kernel differs')
        placed.direct_refs(req)
        intent=read(req['stageInput']);run=read(req['run']);root=Path(run['root'])
        if intent!=flow.identity(req['run'],'cts',req['predecessor']) or req['runId']!=run['runId'] or req['recipe']!=run['recipe'] or req['commonLockSha256']!=run['commonLockSha256'] or checked(req['stageInput'])!=flow.stage_path(root,'cts')/'stage-input.json' or Path(req['nativeRoot'])!=flow.stage_path(root,'cts')/'native':raise ValueError('sealed current-run CTS identity differs')
        if req['semantics']!=policy_semantics(req['common']['activity'],req['common']['case']):raise ValueError('shared policy changed')
        for b,item in req['branches'].items():
            module=read(item['mappedJson'])['modules'][req['common']['top']]
            if item['activityReport']!=activity_report(req['effective']['branches'][b]['library'],module,req['semantics']):raise ValueError('fresh activity derivation differs')
            if item['unitEvidence']['producerRequest']!=req['placementRequest'] or item['unitEvidence']['producerReceipt']!=req['placementReceipt'] or item['unitEvidence']['result']!=item['placementResult'] or item['unitEvidence']['library']!=req['effective']['branches'][b]['library'] or item['unitEvidence']['observation']!=units.verify(checked(item['unitEvidence']['nativeLog']).read_text()):raise ValueError('current-Lib unit evidence differs')
    return req['effective']


def tie_roles(branch,cells):
    result={}
    for role,constant in (('tie_high','1'),('tie_low','0')):
        value=branch['roles'][role]
        if isinstance(value,list) and len(value)==1 and isinstance(value[0],dict):
            item=value[0]
            if set(item)!={'cell','pin'}:raise ValueError('unsupported derived tie role')
            value=[item['cell'],item['pin']]
        if not isinstance(value,list) or len(value)!=2 or any(not isinstance(x,str) for x in value):raise ValueError('one selected tie interface required')
        master,pin=value
        pins=lib_groups(cells.get(master,''),'pin')
        if pin not in pins or not re.search(r'\bdirection\s*:\s*"?output"?\s*;',pins[pin]) or re.findall(r'\bfunction\s*:\s*"([^"]+)"\s*;',pins[pin])!=[constant]:raise ValueError('selected tie truth/interface differs')
        result[role]=value
    return result


def structural_script(req,b,out):
    branch=req['effective']['branches'][b];lib=checked(branch['library']).read_text();cells=lib_groups(lib,'cell')
    allowed=set(branch['allowedMasters'])&set(cells)
    buffer,pin=branch['roles']['cts_buffer'];pins=lib_groups(cells[buffer],'pin')
    functions=re.findall(r'\bfunction\s*:\s*"([^"]+)"\s*;',pins[pin])
    if len(functions)!=1 or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',functions[0]) or functions[0] not in pins:raise ValueError('selected CTS buffer is not scalar noninverting')
    if not re.search(r'\bdirection\s*:\s*"?output"?\s*;',pins[pin]) or not re.search(r'\bdirection\s*:\s*"?input"?\s*;',pins[functions[0]]):raise ValueError('selected buffer direction differs')
    ties=tie_roles(branch,cells)
    guard='\n'.join(['set acg_bufs [get_lib_cells '+cts.quote(buffer)+']','if {[llength $acg_bufs]!=1} {error "selected CTS buffer ambiguous"}','set acg_buf [lindex $acg_bufs 0]','if {![get_property $acg_buf is_buffer] || [get_property $acg_buf dont_use]} {error "selected CTS buffer unavailable"}'])
    lines=[guard,cts.candidate_whitelist_tcl(lib,allowed),cts.inventory_tcl(branch['masterSpec']),
        'set_input_transition 0.1 [all_inputs]','set_clock_transition 0.1 [all_clocks]',
        'set_case_analysis 1 [get_ports rst_ni]',
        'set_max_transition 0.5 [current_design]','set_max_capacitance 0.04 [current_design]','set_max_fanout 20 [current_design]',
        cts.tie_tcl(ties),'repair_clock_inverters','clock_tree_synthesis -sink_clustering_enable -repair_clock_nets -sink_clustering_size 20 -sink_clustering_max_diameter 50 -buf_list '+cts.quote(buffer),
        'detailed_placement -use_diamond_legalizer -max_displacement {516 272}','check_placement -verbose',
        'set_propagated_clock [all_clocks]','estimate_parasitics -placement',cts.tie_tcl(ties,True),cts.inventory_tcl(branch['masterSpec'])]
    return '\n'.join(lines)+'\n'


def native(r,b,output):
    from openroad import Tech,Design
    import odb
    import checked_tcl_eval_v1 as tcl
    import tap_reservation_v2 as taps
    from physical_bringup_placement import geometry,audit_geometry
    req=read(r);effective=recheck(req,False)
    if b not in proof.BRANCHES or Path(output)!=Path(req['nativeRoot'])/b:raise ValueError('CTS branch/output differs')
    out=Path(output);out.mkdir(exist_ok=False);started=time.monotonic();phases=[]
    def mark(name):
        phases.append(dict(phase=name,elapsedSeconds=time.monotonic()-started));(out/'phases.json').write_text(json.dumps(phases)+'\n')
        print('ACG_FRESH_CTS_PHASE '+name+' '+str(phases[-1]['elapsedSeconds']),flush=True)
    def command(text,name):
        tcl.evaluate(design,text,out/(name+'-evaluation.json'));mark(name)
    branch=effective['branches'][b];source=req['branches'][b];reservation=read(source['reservation'])
    tech=Tech();design=Design(tech);design.readDb(str(checked(source['checkpoint'])))
    command('set_thread_count 1\nread_liberty '+cts.quote(checked(branch['library'])),'load')
    command(placed.base.render_restore(effective,b),'restore')
    block=design.getBlock();before=placed.base.snapshot(block)
    if before!=read(source['after']):raise ValueError('fresh placement graph differs')
    rows,_,core=geometry(block);grid=placed.floor.physical.physical_grid(block,block.getDb().getTech())
    if reservation['plan'] is not None:taps.audit_reservation(block,reservation['plan'])
    text=structural_script(req,b,out);(out/'structural.tcl').write_text(text)
    command(text,'structural-cts')
    after=placed.base.snapshot(block);placed.preserve_original_pg(before,after)
    if geometry(block)[0]!=rows or geometry(block)[2]!=core or placed.floor.canonical(placed.floor.physical.physical_grid(block,block.getDb().getTech()))!=placed.floor.canonical(grid):raise ValueError('CTS changed rows/core/tracks/IO')
    physical=audit_geometry(*geometry(block))
    if reservation['plan'] is not None:taps.audit_reservation(block,reservation['plan'])
    design.writeDb(str(out/'4_cts.odb'));design.writeDef(str(out/'4_cts.def'));command('write_verilog '+cts.quote(out/'4_cts.v')+'\nwrite_sdc '+cts.quote(out/'actual-constraints.sdc'),'write-structural')
    fresh=odb.dbDatabase.create();odb.read_db(fresh,str(out/'4_cts.odb'));reopened=fresh.getChip().getBlock()
    if placed.base.snapshot(reopened)!=after or audit_geometry(*geometry(reopened))!=physical:raise ValueError('serialized CTS readback differs')
    if reservation['plan'] is not None:taps.audit_reservation(reopened,reservation['plan'])
    flow.write_new(out/'before.json',before);flow.write_new(out/'after.json',after)
    structural=dict(schemaVersion=SCHEMA,status='SERIALIZED_STRUCTURAL_CTS_ONLY',request=r,branch=b,sourceCheckpoint=source['checkpoint'],checkpoint=ref(out/'4_cts.odb'),finalDef=ref(out/'4_cts.def'),finalVerilog=ref(out/'4_cts.v'),before=ref(out/'before.json'),after=ref(out/'after.json'),reservation=source['reservation'],finalGeometry=physical,constraintExport=ref(out/'actual-constraints.sdc'),constraints=placed.floor.insertion.constraints_readback((out/'actual-constraints.sdc').read_text()),eligibleForFlow=False,eligibleForPpa=False)
    flow.write_new(out/'structural.json',structural);mark('serialized-before-activity')
    hook=reset.optimize_hook(tap_activity.hook(source['activityReport'],activity_reservation(reservation,branch['masterSpec'])))
    (out/'activity.tcl').write_text(hook);command(hook,'scoped-activity')
    command('report_checks -path_delay max -fields {slew cap input_pins nets fanout}\nreport_power','reports')
    command(units.units_tcl('ACG_COMMON_FINAL')+'\n'+units.rc_tcl('ACG_COMMON_FINAL'),'final-units')
    if placed.base.snapshot(block)!=after:raise ValueError('activity/reporting changed structural checkpoint graph')
    recheck(req,False);mark('complete')
    result=dict(structural,status='STRUCTURAL_CTS_ONLY',structural=ref(out/'structural.json'),phases=ref(out/'phases.json'),script=ref(out/'structural.tcl'),activityScript=ref(out/'activity.tcl'),activityReport=source['activityReport'],library=branch['library'],unitEvidence=source['unitEvidence'])
    flow.write_new(out/'result.json',result);print('ACG_FRESH_CTS_SERIALIZED',flush=True)
    return result


def argv(req,r,b,work):return [req['openroad']['path'],'-no_init','-exit','-python',req['source']['path'],'native',r['path'],r['sha256'],b,str(work)]

def lease_shape(r,out,cpu):return dict(schemaVersion='acg.scheduler.allocation.v1',task='fresh-cts-v1',plan=r,planSha256=r['sha256'],output=str(Path(out).resolve()),threads=1,serialCalls=2,nativeSecondsPerCall=[900,900],cleanupSecondsPerCall=4,wallSeconds=2100,maxSeconds=2100,noRetry=True,cpu=cpu)

def verify_lease(r,l,out,affinity):
    value=read(l)
    if type(value.get('cpu')) is not int or value!=lease_shape(r,out,value['cpu']) or set(affinity)!={value['cpu']}:raise ValueError('fresh CTS exact lease differs')
    return value


def phase_readback(phases,log):
    names=[x['phase'] for x in phases]
    if names!=['load','restore','structural-cts','write-structural','serialized-before-activity','scoped-activity','reports','final-units','complete'] or any(type(x['elapsedSeconds']) not in (int,float) or not math.isfinite(x['elapsedSeconds']) or x['elapsedSeconds']<0 for x in phases) or [x['elapsedSeconds'] for x in phases]!=sorted(x['elapsedSeconds'] for x in phases):raise ValueError('actual phase order differs')
    markers=[line.split() for line in log.splitlines() if line.startswith('ACG_FRESH_CTS_PHASE ')]
    if len(markers)!=len(phases) or any(len(row)!=3 or row[1]!=phase['phase'] or float(row[2])!=phase['elapsedSeconds'] for row,phase in zip(markers,phases)):raise ValueError('actual phase log/record differs')
    return phases


def validate_actual(req,r,b,work,actual,log):
    source=req['branches'][b]
    if actual.get('status')!='STRUCTURAL_CTS_ONLY' or actual.get('request')!=r or actual.get('branch')!=b or actual.get('sourceCheckpoint')!=source['checkpoint'] or actual.get('library')!=req['effective']['branches'][b]['library'] or actual.get('reservation')!=source['reservation'] or actual.get('activityReport')!=source['activityReport'] or actual.get('unitEvidence')!=source['unitEvidence'] or actual.get('eligibleForFlow') is not False or actual.get('eligibleForPpa') is not False:raise ValueError('actual CTS source/identity differs')
    for key,name in (('constraintExport','actual-constraints.sdc'),('checkpoint','4_cts.odb'),('finalDef','4_cts.def'),('finalVerilog','4_cts.v'),('before','before.json'),('after','after.json'),('structural','structural.json'),('phases','phases.json'),('script','structural.tcl'),('activityScript','activity.tcl')):
        if checked(actual[key])!=work/name:raise ValueError('actual CTS output ownership differs')
    if checked(actual['script']).read_text()!=structural_script(req,b,work):raise ValueError('actual structural script differs')
    wanted=reset.optimize_hook(tap_activity.hook(source['activityReport'],activity_reservation(read(source['reservation']),req['effective']['branches'][b]['masterSpec'])))
    if checked(actual['activityScript']).read_text()!=wanted:raise ValueError('actual activity script differs')
    if actual['constraints']!=placed.floor.insertion.constraints_readback(checked(actual['constraintExport']).read_text()):raise ValueError('actual common design constraints differ')
    structural=read(actual['structural'])
    if structural!={k:v for k,v in actual.items() if k not in ('structural','phases','script','activityScript','activityReport','library','unitEvidence','status')}|{'status':'SERIALIZED_STRUCTURAL_CTS_ONLY'}:raise ValueError('early structural checkpoint differs')
    phase_readback(read(actual['phases']),log)
    if read(actual['before'])!=read(source['after']):raise ValueError('before snapshot differs')
    placed.preserve_original_pg(read(actual['before']),read(actual['after']))
    if log.count('ACG_FRESH_CTS_SERIALIZED')!=1:raise ValueError('missing actual native completion')
    activity_readback(log,source['activityReport']);tap_activity.verify(log,read(source['reservation']));units.verify(log)
    return actual


def execute(r,l,out):
    start=time.monotonic();req=read(r);recheck(req);verify_lease(r,l,out,os.sched_getaffinity(0))
    if Path(out)!=Path(req['nativeRoot']):raise ValueError('exclusive CTS root differs')
    work=Path(out);work.mkdir(exist_ok=False);result=dict(schemaVersion=SCHEMA,status='FAILED',request=r,lease=l,stageInput=req['stageInput'],runId=req['runId'],branches={},eligibleForFlow=False,eligibleForPpa=False)
    try:
        for b in proof.BRANCHES:
            checked(r);checked(l);recheck(req,False);folder=work/b;log=work/(b+'.log');process={};result['branches'][b]=dict(status='FAILED',process=process)
            remaining=2096-(time.monotonic()-start)
            if remaining<=4:raise TimeoutError('fresh CTS total deadline')
            fresh_lifecycle.run_native(argv(req,r,b,folder),log,min(900,remaining-4),process)
            actual=read(ref(folder/'result.json'));text=log.read_text();validate_actual(req,r,b,folder,actual,text)
            result['branches'][b]=dict(status='STRUCTURAL_CTS_ONLY',process=process,result=ref(folder/'result.json'),checkpoint=actual['checkpoint'],nativeLog=ref(log),commandUnitsReadback=units.verify(text),scopedReadback=activity_readback(text,actual['activityReport']))
        units.compare(*(result['branches'][b]['commandUnitsReadback']['finalWireRcSi'] for b in proof.BRANCHES));result['status']='PAIRED_FRESH_STRUCTURAL_CTS'
    except BaseException as error:result['error']=type(error).__name__+': '+str(error);raise
    finally:
        try:checked(r);checked(l);recheck(req);result['inputsUnchanged']=True
        except BaseException as error:result.update(status='FAILED',inputsUnchanged=False,rehashError=str(error))
        result['elapsedSeconds']=time.monotonic()-start
        if result['elapsedSeconds']>2100:result.update(status='FAILED',deadlineExceeded=True)
        flow.write_new(work/'receipt.json',result)
    if result['status']!='PAIRED_FRESH_STRUCTURAL_CTS':raise RuntimeError('fresh CTS integrity failed')
    return result


@proof.stage_verifier('cts')
def verify(stage_input,receipt_ref):
    receipt=read(receipt_ref);r=receipt['request'];req=read(r);recheck(req)
    if req['stageInput']!=stage_input or checked(receipt_ref)!=Path(req['nativeRoot'])/'receipt.json' or receipt.get('schemaVersion')!=SCHEMA or receipt.get('status')!='PAIRED_FRESH_STRUCTURAL_CTS' or receipt.get('runId')!=req['runId'] or receipt.get('stageInput')!=stage_input or receipt.get('inputsUnchanged') is not True or receipt.get('eligibleForFlow') is not False or receipt.get('eligibleForPpa') is not False or type(receipt.get('elapsedSeconds')) not in (int,float) or not math.isfinite(receipt['elapsedSeconds']) or not 0<=receipt['elapsedSeconds']<=2100 or set(receipt['branches'])!=set(proof.BRANCHES):raise ValueError('completed current-run CTS pair required')
    lease=read(receipt['lease']);verify_lease(r,receipt['lease'],Path(req['nativeRoot']),{lease['cpu']});out={}
    for b,item in receipt['branches'].items():
        p=item['process'];work=Path(req['nativeRoot'])/b
        if item.get('status')!='STRUCTURAL_CTS_ONLY' or item.get('result')!=ref(work/'result.json') or item.get('nativeLog')!=ref(work.parent/(b+'.log')) or type(p.get('pid')) is not int or p['pid']<=0 or p.get('pgid')!=p['pid'] or proof.live_group_members(p['pgid']) or p.get('argv')!=argv(req,r,b,work) or p.get('exitCode')!=0 or p.get('groupAbsent') is not True or p.get('liveMembers')!=[] or type(p.get('elapsedSeconds')) not in (int,float) or not math.isfinite(p['elapsedSeconds']) or not 0<=p['elapsedSeconds']<=904:raise ValueError('actual CTS process/output differs')
        text=checked(item['nativeLog']).read_text();actual=validate_actual(req,r,b,work,read(item['result']),text)
        if item['checkpoint']!=actual['checkpoint'] or item['commandUnitsReadback']!=units.verify(text) or placed.floor.canonical(item['scopedReadback'])!=placed.floor.canonical(activity_readback(text,actual['activityReport'])):raise ValueError('actual CTS readback differs')
        out[b]=actual
    units.compare(*(receipt['branches'][b]['commandUnitsReadback']['finalWireRcSi'] for b in proof.BRANCHES));checked(r);checked(receipt_ref);checked(receipt['lease']);recheck(req)
    return dict(schemaVersion=SCHEMA,status='AUTHENTICATED_FRESH_STRUCTURAL_CTS_PAIR',request=r,receipt=receipt_ref,stageInput=stage_input,effective=req['effective'],common=req['common'],branches=out,eligibleForFlow=False,eligibleForPpa=False)

if __name__=='__main__':
    import sys
    action,path,sha,*args=sys.argv[1:];r=dict(path=path,sha256=sha)
    if action=='check' and not args:recheck(read(r));print('READY_NO_NATIVE')
    elif action=='native' and len(args)==2:native(r,*args)
    elif action=='execute' and len(args)==3:execute(r,dict(path=args[0],sha256=args[1]),args[2])
    else:raise ValueError('invalid fresh CTS command')
