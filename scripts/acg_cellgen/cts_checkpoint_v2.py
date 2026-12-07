"""Internal actual placed-checkpoint CTS diagnostic. No timing/power admission."""
import json,os,re,signal,subprocess,time,hashlib
from pathlib import Path
from paired_physical_flow_v1 import checked,reference
from measured_characterization_v1 import references
from support_role_resolver import lib_groups,lef_blocks
from paired_cts_diagnostic_v1 import input_inventory,require_missing_high_pulse
import scoped_async_runtime_v1 as scoped

def quote(value):
    value=str(value)
    if any(c in value for c in '{}\\\n\r'):raise ValueError('unsafe Tcl literal')
    return '{'+value+'}'

def native_inventory(liberty,lefs,allowed):
    cells=lib_groups(liberty,'cell');macros={}
    for text in lefs:
        for name,body in lef_blocks(text,'MACRO').items():
            if name in macros:raise ValueError('duplicate selected LEF master')
            macros[name]=body
    result={}
    for name in allowed:
        if name not in cells or name not in macros:raise ValueError('missing selected master '+name)
        size=re.findall(r'\bSIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;',macros[name])
        if len(size)!=1:raise ValueError('ambiguous master size')
        lp=lib_groups(cells[name],'pin');pp=lef_blocks(macros[name],'PIN')
        for pin,body in lp.items():
            if pin not in pp:raise ValueError('Liberty pin absent from exact LEF')
            direction=re.findall(r'\bdirection\s*:\s*"?(input|output)"?\s*;',body)
            physical=re.findall(r'\bDIRECTION\s+(INPUT|OUTPUT)\s*;',pp[pin])
            if len(direction)!=1 or physical!=[direction[0].upper()]:raise ValueError('pin direction differs')
        result[name]=dict(sizeUm=list(map(float,size[0])),pins=sorted(lp))
    return result

def validate_roles(liberty,roles):
    cells=lib_groups(liberty,'cell')
    for role,want in (('tie_high','1'),('tie_low','0'),('cts_buffer','A'),('cts_inverter','!A')):
        master,pin=roles[role];pins=lib_groups(cells[master],'pin')
        body=pins[pin]
        functions=re.findall(r'\bfunction\s*:\s*"([^"]+)"\s*;',body)
        if len(functions)!=1 or re.sub(r'[\s()]','',functions[0])!=want:
            raise ValueError('selected support function differs: '+role)
        if not re.search(r'\bdirection\s*:\s*"?output"?\s*;',body):
            raise ValueError('selected role is not output')
        if role.startswith('cts_'):
            if 'A' not in pins or not re.search(r'\bdirection\s*:\s*"?input"?\s*;',pins['A']):
                raise ValueError('selected support input differs')

def inventory_tcl(spec):
    lines=['set acg_allowed [dict create]']
    for name,entry in spec.items():
        lines.append('dict set acg_allowed '+quote(name)+' [list '+' '.join(map(str,entry['sizeUm']))+']')
    lines+=['set acg_counts [dict create]','set acg_dbu [[ord::get_db_tech] getDbUnitsPerMicron]',
        'foreach inst [[ord::get_db_block] getInsts] {',
        ' set m [$inst getMaster]; set name [$m getName]',
        ' if {![dict exists $acg_allowed $name]} {error "unselected actual master $name"}',
        ' lassign [dict get $acg_allowed $name] w h',
        ' if {[$m getWidth]!=round($w*$acg_dbu) || [$m getHeight]!=round($h*$acg_dbu)} {error "master geometry differs"}',
        ' if {[$inst getOrient] ne "R0"} {error "actual non-R0 placement"}',
        ' dict incr acg_counts $name','}',
        'puts "ACG_CTS_MASTERS $acg_counts"']
    return '\n'.join(lines)+'\n'

def candidate_whitelist_tcl(liberty,allowed):
    cells=set(lib_groups(liberty,'cell'));allowed=set(allowed)
    if not allowed or not allowed<=cells:raise ValueError('candidate whitelist has unknown selected cell')
    blocked=sorted(cells-allowed)
    names=' '.join(quote(n) for n in blocked)
    return '\n'.join(['set acg_blocked_candidates [list '+names+']',
        'foreach name $acg_blocked_candidates {',
        ' set matches [get_lib_cells $name]',
        ' if {[llength $matches]!=1} {error "ambiguous blocked library cell $name"}',
        ' set_dont_use $matches','}',
        'puts "ACG_CTS_BLOCKED_CANDIDATES [llength $acg_blocked_candidates]"',
        'report_dont_use'])+'\n'

def tie_classification_tcl():
    return '''proc acg_tie_class {drivers owned sinks btypes other} {
 if {$drivers!=1 || $owned!=1 || $other!=0} {error "tie driver/terminal ownership differs"}
 if {$sinks==0 && [llength $btypes]==0} {return UNUSED_DRIVER_ONLY}
 if {$sinks==1 && [llength $btypes]==0} {return INTERNAL_ONE_INPUT}
 if {$sinks==0 && $btypes eq "OUTPUT"} {return EXTERNAL_ONE_OUTPUT_LOAD_UNAVAILABLE}
 error "tie mixed or multiple consumed endpoints"
}
'''

def tie_tcl(roles,audit=False):
    lines=[tie_classification_tcl(),'set acg_ties 0','set acg_tie_classes [dict create]'] if audit else []
    for role in ('tie_high','tie_low'):
        cell,pin=roles[role]
        if not audit:
            lines.append('repair_tie_fanout -separation 0 [get_lib_pins '+quote(cell+'/'+pin)+']')
            continue
        lines+=['foreach inst [[ord::get_db_block] getInsts] {',
            ' if {[[$inst getMaster] getName] ne '+quote(cell)+'} {continue}',
            ' set port [$inst findITerm '+quote(pin)+']; set net [$port getNet]',
            ' if {$net eq "NULL"} {dict incr acg_tie_classes UNUSED_NULL;continue}',
            ' set sinks 0;set drivers 0;set owned 0;set other 0;set btypes {};set endpoints {}',
            ' foreach p [$net getITerms] {',
            '  set type [[$p getMTerm] getIoType]',
            '  if {$type eq "INPUT"} {incr sinks} elseif {$type eq "OUTPUT"} {incr drivers;if {[$p getId]==[$port getId]} {incr owned}} else {incr other}',
            '  lappend endpoints "[[$p getInst] getName]/[[$p getMTerm] getName]:$type"',' }',
            ' foreach p [$net getBTerms] {lappend btypes [$p getIoType];lappend endpoints "[$p getName]:[$p getIoType]"}',
            ' set class [acg_tie_class $drivers $owned $sinks $btypes $other]',
            ' dict incr acg_tie_classes $class',
            ' if {$class ne "UNUSED_DRIVER_ONLY"} {incr acg_ties}',
            ' puts "ACG_CTS_TIE_ENDPOINTS\t[$inst getName]\t'+pin+'\t[$net getName]\t$class\t[join $endpoints ,]"','}']
    if audit:lines+=['if {$acg_ties==0} {error "missing selected consumed ties"}','puts "ACG_CTS_TIE_CLASSES $acg_tie_classes"']
    return '\n'.join(lines)+'\n'

def load_inputs_tcl(branch):
    # read_db marks already-loaded Liberty cells without masters dont_use.
    # Establish every physical master first; never clear a semantic dont_use.
    lines=['set_thread_count 1','read_db '+quote(branch['placedOdb']['path'])]
    lines.extend('read_lef '+quote(ref['path']) for ref in branch['additionalLefs'])
    lines.append('read_liberty '+quote(branch['library']['path']))
    buffer=branch['roles']['cts_buffer'][0]
    lines+=['set acg_bufs [get_lib_cells '+quote(buffer)+']',
        'if {[llength $acg_bufs]!=1} {error "selected CTS buffer ambiguous"}',
        'set acg_buf [lindex $acg_bufs 0]',
        'if {![get_property $acg_buf is_buffer] || [get_property $acg_buf dont_use]} {error "selected CTS buffer is unavailable"}',
        'puts "ACG_CTS_BUFFER_READY '+buffer+' [get_property $acg_buf is_buffer] [get_property $acg_buf dont_use]"']
    return '\n'.join(lines)+'\n'

def render(plan,branch,out):
    import common_eda_units_v1 as units
    units.validate_policy(plan)
    b=plan['branches'][branch];out=Path(out)
    report=scoped.validate(b['manifest']);lib=checked(b['library']).read_text()
    omitted=set(b['unavailableControlInputs'])
    selected=lib_groups(lib,'cell')
    inventory_lib=re.split(r'\bcell\s*\(',lib,maxsplit=1)[0]
    inventory_lib+='\n'.join('cell ('+m+') {'+selected[m]+'}' for m in b['allowedMasters'])
    caps=input_inventory(inventory_lib,omitted)
    if branch=='treatment':require_missing_high_pulse(lib)
    if omitted!={m+'/'+v['pin'] for m,v in report['masters'].items()} and branch=='treatment':
        raise ValueError('only scoped inactive controls may omit cap')
    validate_roles(lib,b['roles'])
    spec=native_inventory(lib,[checked(x).read_text() for x in b['lefs']],b['allowedMasters'])
    # Body equality is checked in preparation; native widths and actual inventory
    # are checked again against the exact selected LEFs before and after CTS.
    lines=load_inputs_tcl(b).splitlines()
    lines.extend(units.normalize_tcl('ACG_COMMON_BEFORE_RC').splitlines())
    if 'explorationCeiling' in plan['commonPolicy']:
        from cts_exploration_ceiling_v1 import configuration_tcl
        lines.extend(configuration_tcl(plan['commonPolicy']['explorationCeiling']).splitlines())
    lines+=['read_sdc '+quote(b['manifest']['renderedSdc']['path']),
        'source '+quote(plan['setRC']['path']),
        units.units_tcl('ACG_COMMON_AFTER_SOURCE'),units.rc_tcl('ACG_COMMON_AFTER_SOURCE').rstrip(),
        'set_input_transition 0.1 [all_inputs]',
        'set_clock_transition 0.1 [all_clocks]']
    lines.append(inventory_tcl(spec))
    lines.append(candidate_whitelist_tcl(lib,b['allowedMasters']))
    lines.append(tie_tcl(b['roles']))
    lines+=['detailed_placement -use_diamond_legalizer -max_displacement {516 272}',
        'check_placement -verbose',tie_tcl(b['roles'],True),
        'repair_clock_inverters',
        'clock_tree_synthesis -sink_clustering_enable -repair_clock_nets -sink_clustering_size 20 -sink_clustering_max_diameter 50 -buf_list '+quote(b['roles']['cts_buffer'][0]),
        'detailed_placement -use_diamond_legalizer -max_displacement {516 272}',
        'check_placement -verbose','set_propagated_clock [all_clocks]',
        'estimate_parasitics -placement',inventory_tcl(spec),tie_tcl(b['roles'],True),scoped.hook(report),
        'set ::env(ACG_CTS_OBSERVATION) '+quote(out/'pins.tsv'),
        'source '+quote(plan['observer']['path']),
        units.units_tcl('ACG_COMMON_FINAL'),units.rc_tcl('ACG_COMMON_FINAL'),
        'write_db '+quote(out/'4_cts.odb'),'write_def '+quote(out/'4_cts.def'),
        'write_verilog '+quote(out/'4_cts.v'),'puts "ACG_CTS_DIAGNOSTIC_COMPLETE"','exit']
    return '\n'.join(lines)+'\n',report,caps

def render_smoke(plan,work):
    import common_eda_units_v1 as units
    s=plan['observerSmoke'];work=Path(work)
    return '\n'.join(['set_thread_count 1','read_lef '+quote(s['technology']['path']),
        'read_lef '+quote(s['lef']['path']),'read_liberty '+quote(s['library']['path']),
        'read_verilog '+quote(s['verilog']['path']),'link_design cts_observer_smoke',
        units.normalize_tcl('ACG_COMMON_SMOKE'),'set_input_transition 0.1 [all_inputs]',
        'set_load 0.02 [all_outputs]','set ::env(ACG_CTS_OBSERVATION) '+quote(work/'pins.tsv'),
        'source '+quote(plan['observer']['path']),'puts "ACG_OBSERVER_SMOKE_COMPLETE"','exit'])+'\n'

def validate_smoke(path):
    import csv,math
    lines=[s for s in Path(path).read_text().splitlines() if not s.startswith('#')]
    rows={r['pin']:r for r in csv.DictReader(lines,delimiter='\t')}
    if set(rows)!={'A','X'}:raise ValueError('smoke exact actual pins required')
    for key in ('slewRise','slewFall'):
        if not math.isclose(float(rows['A'][key]),.1,rel_tol=1e-6,abs_tol=0):
            raise ValueError('native slew UI unit/API differs')
    if not math.isclose(float(rows['X']['totalCap']),20e-15,rel_tol=1e-6,abs_tol=0):
        raise ValueError('native capacitance SI unit/API differs')
    return dict(status='ACTUAL_API_UNITS_VERIFIED',inputSlewNs=.1,outputLoadF=20e-15)

class Cancelled(RuntimeError):pass
def run_native(argv,log,timeout,process):
    child=None;old={};start=time.monotonic()
    def cancel(sig,frame):raise Cancelled('controller received signal '+str(sig))
    for sig in (signal.SIGTERM,signal.SIGINT):old[sig]=signal.signal(sig,cancel)
    try:
        # Block signals during registration so cleanup always owns the new session.
        mask=signal.pthread_sigmask(signal.SIG_BLOCK,set(old))
        try:
            with Path(log).open('xb') as stream:
                child=subprocess.Popen(argv,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True,
                    env=dict(os.environ,OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1'),
                    preexec_fn=lambda:signal.pthread_sigmask(signal.SIG_SETMASK,mask))
                process.update(pid=child.pid,pgid=child.pid,argv=argv)
                print(json.dumps(process),flush=True)
        finally:signal.pthread_sigmask(signal.SIG_SETMASK,mask)
        process['exitCode']=child.wait(timeout=timeout)
        if process['exitCode']!=0:raise RuntimeError('native CTS exit '+str(process['exitCode']))
    finally:
        if child:
            for sig in (signal.SIGTERM,signal.SIGKILL):
                try:os.killpg(child.pid,sig)
                except ProcessLookupError:break
                if sig==signal.SIGTERM:time.sleep(.1)
            try:child.wait(timeout=2)
            except subprocess.TimeoutExpired:pass
            # Retained process-group evidence counts live members, excluding zombies.
            members=[]
            for p in Path('/proc').glob('[0-9]*/stat'):
                try:
                    tail=p.read_text().rsplit(')',1)[1].split()
                    if int(tail[2])==child.pid and tail[0]!='Z':members.append(int(p.parent.name))
                except (OSError,ValueError,IndexError):continue
            process.update(groupAbsent=not members,liveMembers=members,elapsedSeconds=time.monotonic()-start)
            if members:raise RuntimeError('native group cleanup uncertain')
        for sig,handler in old.items():signal.signal(sig,handler)

def execute(plan_ref,lease_ref,output):
    import common_eda_units_v1 as units
    plan=json.loads(checked(plan_ref).read_text());checked(lease_ref)
    refs=[plan_ref,lease_ref,*references(plan)]
    for ref in refs:checked(ref)
    if plan['schemaVersion']!='acg.checkpoint-cts-diagnostic.v1' or plan['publishPpa'] is not False:
        raise ValueError('internal diagnostic plan only')
    if type(plan.get('branchTimeoutSeconds')) is not int or plan['branchTimeoutSeconds']!=600:
        raise ValueError('exact reviewed 600 second branch limit required')
    units.validate_policy(plan)
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    result=dict(status='FAILED',lease=lease_ref,plan=plan_ref,branches={},eligibleForFlow=False,eligibleForPpa=False)
    started=time.monotonic()
    try:
        smoke=output/'smoke';smoke.mkdir()
        script=smoke/'smoke.tcl';script.write_text(render_smoke(plan,smoke))
        result['observerSmoke']={'process':{},'script':reference(script)}
        run_native([plan['openroad']['path'],'-no_init','-exit',str(script)],smoke/'native.log',10,result['observerSmoke']['process'])
        result['observerSmoke']['readback']=validate_smoke(smoke/'pins.tsv')
        smoke_text=(smoke/'native.log').read_text()
        result['observerSmoke']['commandUnitsReadback']=dict(
            unitsSi=units.record(smoke_text,'ACG_COMMON_SMOKE_UNITS',units.SCALES),
            roundTrip=units.record(smoke_text,'ACG_COMMON_SMOKE_ROUNDTRIP',[1.]*8))
        for branch in ('reference','treatment'):
            work=output/branch;work.mkdir()
            deck,report,caps=render(plan,branch,work)
            path=work/'cts.tcl';path.write_text(deck)
            process={};result['branches'][branch]=dict(status='FAILED',process=process,script=reference(path))
            run_native([plan['openroad']['path'],'-no_init','-exit',str(path)],work/'native.log',plan['branchTimeoutSeconds'],process)
            text=(work/'native.log').read_text()
            if 'ACG_CTS_DIAGNOSTIC_COMPLETE' not in text:raise ValueError('missing actual CTS completion marker')
            unit_readback=units.verify(text)
            readback=scoped.readback(text,report)
            result['branches'][branch].update(status='STRUCTURAL_CTS_ONLY',scopedReadback=readback,commandUnitsReadback=unit_readback,
                checkpoint=reference(work/'4_cts.odb'),observation=reference(work/'pins.tsv'),
                mappedVerilog=reference(work/'4_cts.v'),physicalDef=reference(work/'4_cts.def'),nativeLog=reference(work/'native.log'))
        reference_units=result['branches']['reference']['commandUnitsReadback']
        treatment_units=result['branches']['treatment']['commandUnitsReadback']
        units.compare(treatment_units['finalWireRcSi'],reference_units['finalWireRcSi'])
        result['commonPhysicalReadback']=dict(status='NORMALIZED_UNITS_RC_MATCH',
            wireRcSi=reference_units['finalWireRcSi'],
            commandUnits=plan['commonPolicy']['commandUnits'],conversionRelativeTolerance=2e-6)
        result['status']='STRUCTURAL_CTS_ONLY'
    except BaseException as error:
        result['error']=type(error).__name__+': '+str(error)
        raise
    finally:
        try:
            for ref in refs:checked(ref)
            result['inputsUnchanged']=True
        except BaseException as error:
            result['inputsUnchanged']=False;result['rehashError']=str(error);result['status']='FAILED'
            for entry in result['branches'].values():entry['status']='FAILED_INPUT_REVALIDATION'
        if 'observerSmoke' in result:
            result['observerSmoke']['retainedArtifacts']=[reference(p) for p in sorted((output/'smoke').iterdir()) if p.is_file()]
        for branch,entry in result['branches'].items():
            work=output/branch
            entry['retainedArtifacts']=[reference(p) for p in sorted(work.iterdir()) if p.is_file()]
        result['elapsedSeconds']=time.monotonic()-started
        (output/'receipt.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
