"""Internal structural CTS only: never publish PPA or run post-CTS stages.

An externally authenticated pair plan supplies exact selected libraries, nominal
input measurement references and common policies. No flow admission is granted.
"""
import json,math,re,time,os
from pathlib import Path
from measured_characterization_v1 import diagnostic_policy,verify_bridge,references
from paired_physical_flow_v1 import checked,reference
from support_role_resolver import lib_groups


def input_inventory(liberty,omitted_controls):
    """No unknown input may silently become a zero-capacitance STA sink."""
    if not re.search(r'capacitive_load_unit\s*\(\s*1(?:\.0+)?\s*,\s*"?pf"?\s*\)',liberty,re.I):
        raise ValueError('explicit pF capacitance unit required')
    cells=lib_groups(liberty,'cell');found={};omitted=set()
    for master,body in cells.items():
        for pin,text in lib_groups(body,'pin').items():
            if not re.search(r'\bdirection\s*:\s*"?input"?\s*;',text):continue
            key=master+'/'+pin
            values=re.findall(r'(?<![\w])capacitance\s*:\s*([^;]+);',text)
            directional=[re.findall(r'\b'+edge+r'_capacitance\s*:\s*([^;]+);',text)
                         for edge in ('rise','fall')]
            if key in omitted_controls:
                omitted.add(key)
                if values or any(directional):raise ValueError('inactive unavailable control cap must not be invented')
                continue
            if len(values)>1 or any(len(v)>1 for v in directional):raise ValueError('duplicate input cap: '+key)
            if any(directional) and not all(directional):raise ValueError('both directional input caps required: '+key)
            actual=values+[v[0] for v in directional if v]
            if not actual:raise ValueError('explicit input capacitance missing: '+key)
            numbers=list(map(float,actual))
            if any(not math.isfinite(v) or v<=0 for v in numbers):raise ValueError('invalid input cap: '+key)
            # Conservative diagnostic envelope of retained scalar/directional values;
            # the original Liberty and its edge-specific caps remain unchanged.
            value=max(numbers)
            found[key]=value*1e-12
    if omitted!=set(omitted_controls):raise ValueError('unknown inactive control input')
    if not found:raise ValueError('empty actual input inventory')
    return found


def prepare_inputs(manifest,diagnostic):
    """Validate explicit diagnostic scoping and pinned existing measurement records."""
    if diagnostic.get('schemaVersion')!='acg.paired-cts-diagnostic.v1':
        raise ValueError('internal diagnostic request required')
    if manifest.get('activity',{}).get('kind')!='scoped-async-inactive-v1':
        raise ValueError('actual inactive-control operation is required')
    common=json.loads(checked(diagnostic['commonPolicy']).read_text())
    diagnostic_policy(manifest['makeVariables'],common)
    for ref in diagnostic['sourceClosure']:checked(ref)
    libs=manifest['closureAudit']['customLibertyFiles']
    if len(libs)!=1 or libs[0]['sha256']!=manifest['selectedLibertySha256']:
        raise ValueError('one exact selected diagnostic Liberty required')
    text=checked(libs[0]).read_text()
    if manifest['branch']=='treatment':require_missing_high_pulse(text)
    declared=diagnostic['unavailableControlInputs']
    if type(declared) is not list or len(set(declared))!=len(declared):
        raise ValueError('exact inactive input inventory required')
    actual=input_inventory(text,set(declared))
    # Payload values are not authority: their source artifacts and measurement
    # registry are independently pinned by the owner of this offline request.
    coverage=json.loads(checked(diagnostic['inputMeasurementRegistry']).read_text())
    if coverage.get('selectedLiberty')!=libs[0]:raise ValueError('input registry selected identity differs')
    if set(coverage['pins'])!=set(actual):raise ValueError('exact actual input measurement inventory required')
    for key,value in actual.items():
        item=coverage['pins'][key]
        if item.get('sourceKind') not in ('actual-paired-measurement','official-vendor-library'):
            raise ValueError('unmeasured input capacitance: '+key)
        if manifest['branch']=='treatment' and item['sourceKind']=='official-vendor-library':
            raise ValueError('vendor values cannot replace research measurements')
        if type(item['capacitanceF']) not in (float,int) or not math.isclose(item['capacitanceF'],value,rel_tol=1e-10):
            raise ValueError('selected input cap differs from registry: '+key)
        if not item.get('evidence'):raise ValueError('missing input measurement evidence')
        for ref in item['evidence']:checked(ref)
    if set(coverage.get('unavailableControlInputs',[]))!=set(declared):
        raise ValueError('inactive-control scope differs')
    replays=[]
    for item in diagnostic['measuredCombinational']:
        replays.append(verify_bridge(item['result'],libs[0],item['expected']))
    if manifest['branch']=='treatment':
        measured={m for r in replays for m in r['masters']}
        required=set(diagnostic['requiredMeasuredSupportMasters'])
        if not required or not required.issubset(measured):
            raise ValueError('actual measured selected support is missing')
    return dict(policy=common,inputPins=actual,registry=coverage,measuredSupport=replays,
        eligibleForFlow=False,eligibleForPpa=False)


def execute(manifest,diagnostic,workdir):
    """Run same locked synth/CTS algorithm; stop before any PDN/route/finish."""
    from paired_ibex import prepare_activity,prepare_physical
    from scan_ibex import checked_snapshot,configure_locked_python,_run_make,verify_resolved_make
    from scan_ibex_inputs import audit,verify
    import support_role_integration_v1 as support
    import paired_physical_flow_v1 as physical
    inputs=prepare_inputs(manifest,diagnostic)
    timeout=manifest['timeoutSeconds']
    if type(timeout) is not int or not 1<=timeout<=7200:raise ValueError('bounded diagnostic required')
    if manifest['branch'] not in ('reference','treatment'):raise ValueError('unknown branch')
    workdir=Path(workdir).resolve();workdir.mkdir(parents=True,exist_ok=False)
    deadline=time.monotonic()+timeout
    configure_locked_python(manifest.get('pythonExecutable'),workdir/'locked-bin',os.environ)

    # A recursive exact-reference inventory is rechecked even after native failure.
    pinned=list(references(manifest))+list(references(diagnostic))
    for ref in pinned:checked(ref)
    activity,scoped_report=prepare_activity(manifest)
    import scoped_async_runtime_v1 as scoped
    permitted={m+'/'+e['pin'] for m,e in scoped_report['masters'].items()}
    if set(diagnostic['unavailableControlInputs'])!=permitted:
        raise ValueError('only actual declared inactive FF controls may omit caps')
    variables=validate_variables(manifest)
    flow=checked_snapshot(manifest['flowSource'],workdir/'flow',manifest['flowInventory'])
    make=str(verify(manifest['makeExecutable']))
    variables.update(WORK_HOME=str(workdir/'work'),FLOW_VARIANT='scan',SKIP_DETAILED_ROUTE='0')
    from cts_support_prepare_v1 import prepare as prepare_cts_support
    support_report,variables=prepare_cts_support(manifest,variables,workdir/'support.json')
    physical_report,variables=prepare_physical(manifest,flow,variables,workdir/'physical',support_report)
    if physical_report is None:raise ValueError('explicit common R0 physical overlay required')
    diagnostic_policy(variables,inputs['policy'])
    required={p['cell'] for role in ('cts_buffer','cts_inverter')
              for p in support_report['roles'][role]}
    measured={m for r in inputs['measuredSupport'] for m in r['masters']}
    if manifest['branch']=='treatment' and not required.issubset(measured):
        raise ValueError('actual measured selected CTS roles required')
    audit_manifest=dict(manifest['closureAudit'],supportMasters=support_report['supportMasters'])
    audit(audit_manifest)
    observation=workdir/'cts-domain.tsv';cts_def=workdir/'4_cts.def'
    observer=checked(diagnostic['domainObserver'])
    post=workdir/'post-cts.tcl'
    post.write_text(scoped.hook(scoped_report)+
        '\nset ::env(ACG_CTS_OBSERVATION) {'+str(observation)+'}\n'+observer.read_text()+
        '\nwrite_def {'+str(cts_def)+'}\n'+tie_audit_tcl(support_report))
    hook_ref=reference(post)
    if 'PRE_CTS_TCL' in variables or 'POST_CTS_TCL' in variables:
        raise ValueError('diagnostic hooks may not replace existing hooks')
    variables['POST_CTS_TCL']=str(post)
    if type(manifest['seed']) is not int or not 0<=manifest['seed']<=2147483647:
        raise ValueError('explicit bounded common physical seed required')
    variables.update(GPL_RANDOM_SEED=str(manifest['seed']),GRT_SEED=str(manifest['seed']),OR_SEED=str(manifest['seed']))
    resolved=verify_resolved_make(make,flow,variables,audit_manifest,workdir/'resolved.mk')
    def run_stage(target):
        import subprocess
        if target not in ('synth','cts'):raise ValueError('structural CTS stop is mandatory')
        for ref in pinned:checked(ref)
        support.recheck(support_report);physical.recheck(physical_report)
        scoped.recheck(manifest,scoped_report);checked(hook_ref)
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('structural CTS deadline expired')
        support.capture(make,flow,variables,support_report,workdir/(target+'-capture.mk'),
                        timeout=min(15,remaining))
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('structural CTS deadline expired')
        try:output=_run_make(make,flow,variables,target,remaining)
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired) as error:
            output=error.stdout or error.output or ''
            if isinstance(output,bytes):output=output.decode(errors='replace')
            (workdir/(target+'.log')).write_text(output)
            raise
        (workdir/(target+'.log')).write_text(output)
        return output
    try:
        run_stage('synth')
        log=run_stage('cts')
        readback=scoped.readback(log,scoped_report)
        results=workdir/'work/results'/manifest['platform']/manifest['designNickname']/'scan'
        odb=reference(results/'4_cts.odb')
        if not Path(odb['path']).stat().st_size:raise ValueError('empty actual CTS checkpoint')
        final=dict(audit_manifest,mappedVerilog=reference(results/'1_2_yosys.v'),physicalDef=reference(cts_def))
        closure=audit(final)
        domain=parse_observation(observation,diagnostic['characterizationDomains'],inputs['inputPins'],
                                 set(diagnostic['unavailableControlInputs']),diagnostic['knownSlewSourceNets'])
        result=dict(schemaVersion='acg.paired-cts-observation.v1',status='STRUCTURAL_CTS_ONLY',
            branch=manifest['branch'],planSha256=manifest['planSha256'],checkpoint=odb,
            mappedVerilog=final['mappedVerilog'],physicalDef=final['physicalDef'],
            observation=reference(observation),domain=domain,activity=activity,
            scopedReadback=readback,closureAudit=closure,resolvedConfig=resolved,
            inputs=inputs,eligibleForPpa=False,eligibleForFlow=False,
            limitations=['STA extrapolated coordinates are measurement proposals, not electrical validation',
                'No PG, routing, whole-chip DRC, complete timing or power qualification'])
        (workdir/'result.json').write_text(json.dumps(result,allow_nan=False,indent=2)+'\n')
        return result
    finally:
        for ref in pinned:checked(ref)
        checked(hook_ref);support.recheck(support_report);physical.recheck(physical_report)
        scoped.recheck(manifest,scoped_report)


def validate_variables(manifest):
    if manifest.get('schemaVersion')!='acg.paired-ibex-native.v1' or not re.fullmatch('[a-f0-9]{64}',manifest.get('planSha256','')):
        raise ValueError('immutable paired manifest identity required')
    variables=dict(manifest['makeVariables']);audit=manifest['closureAudit']
    forbidden=('WORK_HOME','FLOW_VARIANT','GPL_RANDOM_SEED','GRT_SEED','OR_SEED',
        'SKIP_DETAILED_ROUTE','PRE_FINAL_REPORT_TCL','POST_FINAL_REPORT_TCL',
        'PRE_CTS_TCL','POST_CTS_TCL')
    if any(k in variables for k in forbidden):raise ValueError('reserved diagnostic variable')
    for key in ('BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES','LIB_FILES','SC_LEF','GDS_FILES'):
        if str(variables.get(key,'')).split()!=audit['resolvedConfig'][key]:
            raise ValueError('frozen closure variable differs: '+key)
    for key in ('ADDITIONAL_LIBS','ADDITIONAL_LEFS','ADDITIONAL_GDS'):
        if variables.get(key,''):raise ValueError('additional technology library forbidden')
    for key in ('RCX_RULES','SDC_FILE','OPENROAD_EXE','YOSYS_EXE','DESIGN_CONFIG'):
        if str(checked(manifest['frozenInputs'][key]))!=str(Path(variables[key]).resolve()):
            raise ValueError('frozen native input differs: '+key)
    for key,group in (('selectedLefSha256','customLefFiles'),('commonGdsSha256','customGdsFiles')):
        if manifest[key] not in {r['sha256'] for r in audit[group]}:
            raise ValueError('selected physical provenance absent')
    if str(variables.get('NUM_CORES'))!='1':raise ValueError('one-thread structural diagnostic required')
    return variables


def tie_audit_tcl(report):
    lines=['set acg_tie_count 0']
    for role in ('tie_high','tie_low'):
        if role not in report['roles']:raise ValueError('selected tie role missing')
        for provider in report['roles'][role]:
            cell,pin=provider['cell'],provider['pin']
            if not all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]*',v or '') for v in (cell,pin)):
                raise ValueError('unsafe selected tie identity')
            lines+=['foreach inst [[ord::get_db_block] getInsts] {',
                ' if {[[$inst getMaster] getName] ne {'+cell+'}} {continue}',
                ' set port [$inst findITerm {'+pin+'}]',
                ' if {$port eq "NULL" || [$port getNet] eq "NULL"} {error "unconnected selected tie"}',
                ' set sinks 0',
                ' foreach sink [[$port getNet] getITerms] {',
                '  if {[[$sink getMTerm] getIoType] eq "INPUT"} {incr sinks}',
                ' }',
                ' if {$sinks!=1 || [llength [[$port getNet] getBTerms]]!=0} {error "tie is not repaired per load"}',
                ' incr acg_tie_count','}']
    lines+=['if {$acg_tie_count==0} {error "no actual selected tie inventory"}',
        'puts "ACG_DIAGNOSTIC_TIES_ONE_SINK=$acg_tie_count"']
    return '\n'.join(lines)+'\n'


def parse_observation(path,domains,caps,omitted,known_slew_nets=()):
    import csv
    with Path(path).open() as stream:
        if stream.readline().strip()!='# schema=acg.cts-domain-observation.v1 slew=ns net_capacitance=F geometry=DBU':
            raise ValueError('native observation units/schema differ')
        rows=list(csv.DictReader(stream,delimiter='\t'))
    if not rows:raise ValueError('missing actual CTS pins')
    unknown=unknown_slew_nets(rows,domains,omitted,set(known_slew_nets))
    seen=set();counts={};outside=0;unavailable=0;reported=[]
    for row in rows:
        key=row['master']+'/'+row['pin'];identity=row['instance']+'/'+row['pin']
        if identity in seen:raise ValueError('duplicate actual pin')
        seen.add(identity);counts[row['master']]=counts.get(row['master'],0)+1
        if row['orient']!='R0':raise ValueError('actual CTS orientation outside common R0 policy')
        if row['direction']=='INPUT' and key not in caps and key not in omitted:
            raise ValueError('actual input has unknown capacitance: '+key)
        if key in omitted:
            status='INACTIVE_CONTROL_CAP_UNAVAILABLE'
        elif row['master'] not in domains:
            raise ValueError('actual master lacks explicit characterization-domain declaration')
        else:
            domain=domains[row['master']]
            if domain.get('timingAvailable') is False:
                status='TIMING_UNAVAILABLE';unavailable+=1
            elif domain.get('timingAvailable') is not True:raise ValueError('explicit timing availability required')
            elif row['net'] in unknown:
                status='UPSTREAM_TIMING_UNAVAILABLE';unavailable+=1
            else:
                status=coordinate_status(row,domain)
                outside+=status=='OUTSIDE_MEASURED_RECTANGLE'
        reported.append(dict(row,domainStatus=status))
    return dict(pinCount=len(rows),masters=counts,outsidePins=outside,
        timingUnavailablePins=unavailable,coordinates=reported,
        scope='STA modeled slew/load only; rectangle membership is not electrical validation')


def coordinate_status(row,domain):
    def number(value):
        value=float(value)
        if not math.isfinite(value) or value<0:raise ValueError('invalid native STA coordinate')
        return value
    slew=[number(row[k])*1e-9 for k in ('slewRise','slewFall')]
    if row['totalCap']=='UNAVAILABLE':return 'LOAD_UNAVAILABLE'
    load=number(row['totalCap'])
    sr=domain['slewSeconds'];lr=domain['loadFarads']
    if (len(sr)!=2 or len(lr)!=2 or not 0<number(sr[0])<=number(sr[1])
        or not 0<number(lr[0])<=number(lr[1])):
        raise ValueError('invalid declared measured rectangle')
    return ('INSIDE_MEASURED_RECTANGLE' if all(sr[0]<=s<=sr[1] for s in slew)
        and lr[0]<=load<=lr[1] else 'OUTSIDE_MEASURED_RECTANGLE')


def latch_diagnostic_derivative(source):
    """Remove only the historically censored, nonidentifiable high-width table.

    This fixed preimage is intentionally limited to the retained latch writer;
    a changed producer requires an explicit new transformation review.
    """
    preimage='''        rise_constraint (pulse_grid) {
          values ("0.40000000000000002");
        }
'''
    if source.count(preimage)!=1 or source.count('timing_type : min_pulse_width;')!=1:
        raise ValueError('unsupported latch pulse derivative preimage')
    derived=source.replace(preimage,'',1)
    require_missing_high_pulse(derived)
    return derived


def require_missing_high_pulse(source):
    # The retained writer uses pulse_grid exclusively for min-pulse tables.
    # Fail closed rather than letting a missing-evidence high constraint be consumed.
    if re.search(r'\brise_constraint\s*\(\s*pulse_grid\s*\)',source):
        raise ValueError('unsupported high pulse constraint must not be consumed')
    if 'timing_type : min_pulse_width;' not in source or 'fall_constraint (pulse_grid)' not in source:
        raise ValueError('measured low pulse table must remain explicit')


def unknown_slew_nets(rows,domains,omitted,known_sources):
    """Conservative graph propagation; never infer a slew from a missing arc.

    Known roots must be explicit scientific input/clock declarations. This does
    not authenticate modeled slew as an electrical measurement.
    """
    from collections import defaultdict,deque
    drivers=defaultdict(list);inputs=defaultdict(set);outputs=defaultdict(set)
    consumers=defaultdict(set);all_nets=set();unknown=set()
    for row in rows:
        net=row['net'];all_nets.add(net);inst=row['instance']
        if row['direction']=='OUTPUT':
            drivers[net].append(inst);outputs[inst].add(net)
            if domains.get(row['master'],{}).get('timingAvailable') is not True:unknown.add(net)
        elif row['direction']=='INPUT' and row['master']+'/'+row['pin'] not in omitted:
            inputs[inst].add(net);consumers[net].add(inst)
    unknown.update(net for net in all_nets if not drivers[net] and net not in known_sources)
    unknown.update(net for net in all_nets if len(drivers[net])>1)
    queue=deque(unknown)
    while queue:
        for inst in consumers[queue.popleft()]:
            for net in outputs[inst]-unknown:
                unknown.add(net);queue.append(net)
    return unknown
