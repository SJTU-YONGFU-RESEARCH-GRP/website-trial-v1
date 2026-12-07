"""Map the frozen Ibex RTL with the exact eight-cell platform library export."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from m02_7t_dff_catalog import read, ref, save
from m02_clock_buffer_domain import derive
from paired_ibex import configure_locked_python, design_conditions, PAIR_CONDITION_KEYS
from support_role_resolver import lef_blocks, lib_groups, one

ROOT = Path(__file__).resolve().parents[2]
COMMON = Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4')
FLOW = COMMON/'flow'
PINS = {'INV':{'A','Y'},'BUF':{'A','Y'},'NAND2':{'A','B','Y'},
        'LATCH_N':{'D','GATE_N','Q'},'DFF_RESET':{'D','CLK','RN','Q'},
        'DFF_SET':{'D','CLK','SN','Q'},'TIEHI':{'HI'},'TIELO':{'LO'}}


def experiment_identity(receipt):
    identity = {"coordinate": receipt.get("coordinate")}
    if not any(key in receipt for key in ("pointId","variables","admission")):
        return identity
    from m02_7t_dff_catalog import load
    admission = load(receipt["admission"])
    point = admission["point"]
    prep = point["preparation"]
    if (point["pointId"] != receipt["pointId"] or prep["variables"] != receipt["variables"]
            or prep["coordinate"] != identity["coordinate"] or prep["id"] != receipt["preparation"]["id"]
            or admission["repeatId"] != prep["id"] or admission["catalog"] != receipt["catalog"]
            or admission["recipe"] != receipt["recipe"] or prep["manifest"] != receipt["preparationManifest"]):
        raise ValueError("Ibex library differs from the admitted sample")
    return dict(identity, pointId=point["pointId"], variables=prep["variables"], admission=receipt["admission"])


def verify_export(directory):
    record = read(directory/'receipt.json')
    prep = record['preparation']
    views = directory/'export'
    mf = views/'library-manifest.json'
    manifest = read(mf)
    if prep['status'] != 'constructed' or ref(mf)['sha256'] != prep['assembly']['manifest']['sha256']:
        raise ValueError('Library export has no matching constructed platform receipt')
    masters = {i['function']:i['actualMaster'] for i in prep['items'] if i['status']=='complete'}
    if len(set(masters.values())) != 8 or len(prep['items']) != 8 or set(masters) != set(PINS) or sorted(masters.values()) != sorted(manifest['requiredMasters']):
        raise ValueError('Ibex needs eight distinct completed function bindings')
    files = {}
    for key,name in [('liberty','merged.lib'),('lef','merged.lef'),('commonGds','common.gds')]:
        path = views/name
        if ref(path)['sha256'] != manifest['outputs'][key]['sha256']:
            raise ValueError('Library export drift: '+name)
        files[key]=path
    macros = lef_blocks(files['lef'].read_text(),'MACRO')
    cells = lib_groups(files['liberty'].read_text(),'cell')
    site = record['settings']['assembly']['expectedSite']
    if set(masters.values()) != set(macros) or set(macros) != set(cells):
        raise ValueError('Liberty or LEF master inventory differs')
    for role,master in masters.items():
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',master):
            raise ValueError('Unsupported Verilog master identifier: '+master)
        macro = macros[master]
        physical_pins = lef_blocks(macro,'PIN')
        signal_pins = lib_groups(cells[master],'pin')
        if (set(physical_pins) != PINS[role] | {'VDD','VSS'} or set(signal_pins) != PINS[role]
                or one(r'^\s*SITE\s+(\w+)\s*;',macro,master) != site):
            raise ValueError('Cell site or pins differ: '+master)
        for pin, timing in signal_pins.items():
            expected = 'output' if pin in {'Q','Y','HI','LO'} else 'input'
            direction = one(r'^\s*DIRECTION\s+(\w+)\s*;',physical_pins[pin],master+'/'+pin)
            timing_direction = one(r'(?:^|[;}])\s*direction\s*:\s*"?(\w+)"?\s*;',timing,master+'/'+pin)
            if timing_direction != expected or direction.lower() != expected:
                raise ValueError('Signal pin direction differs: '+master+'/'+pin)
    return masters,site,files


def verify_clock_readback(request, library, measured, recorded):
    from tempfile import TemporaryDirectory
    from m02_check_dff_clock_output import sta_clock_readback
    if ref(Path(recorded['log']['path'])) != recorded['log']:
        raise ValueError('Backend clock readback changed')
    with TemporaryDirectory() as tmp:
        observed = sta_clock_readback(request, library, measured, Path(tmp))
    if observed['picoseconds'] != recorded['picoseconds'] or observed['log']['sha256'] != recorded['log']['sha256']:
        raise ValueError('Backend clock readback differs from OpenSTA')


def final_async_timing(request, row, library, folder):
    from m02_7t_dff_catalog import load
    from m02_publish_dff_release import sta_pulse_readback, sta_readback
    stored = load(row['characterization'])['measurement']
    from m02_release_state_binding import resolve
    request,state = resolve(request,stored)
    release = stored['extractedRelease']
    if release['evidence'] != request['releaseEvidence']:
        raise ValueError('Final asynchronous constraints use a different measurement')
    folder.mkdir(parents=True, exist_ok=True)
    if row.get('releaseState')!=state:
        raise ValueError('Backend release-state source differs')
    limits = dict(release['passSeconds'],**(state['passSeconds'] if state else {}))
    seconds, log = sta_readback(request, library, limits, folder)
    if seconds != row['seconds']:
        raise ValueError('Final asynchronous constraints differ from the selected cell')
    result = dict(seconds=seconds, log=ref(log))
    if 'extractedPulseEvidence' in request:
        pulse = stored['extractedPulse']
        if pulse['evidence'] != request['extractedPulseEvidence']:
            raise ValueError('Final asynchronous pulse uses a different measurement')
        from m02_async_state_liberty import effective_pulse
        pulse = effective_pulse(request,stored)
        result.update(lowPulsePs=pulse['passPs'], pulseLog=sta_pulse_readback(request, library, pulse, folder))
    return result


def verify_final_dff_loads(library, request, row):
    from m02_dff_input_load import readback
    from m02_7t_dff_catalog import load
    evidence = request.get('fullEventLoadEvidence')
    if not evidence and 'fullEventLoads' not in row:
        return
    if not evidence or row.get('fullEventLoads', {}).get('source') != evidence:
        raise ValueError('Final DFF load evidence differs from the selected request')
    cell = load(evidence)['cells'][request['master']]
    pins = cell['views']['direct']['pins']
    actual = readback(library, request['master'], pins)
    if actual != row['fullEventLoads']['openstaPf']:
        raise ValueError('Final input capacitances differ from selected measurements')


def final_dff_timing(library, release_check):
    """Measure data and clock constraints in the Liberty selected after all transformations."""
    from tempfile import TemporaryDirectory
    from m02_7t_dff_catalog import load
    from m02_dff_clock_width_view import probe
    from m02_read_dff_data_arcs import read_arcs
    release = load(release_check)
    cells = {}
    with TemporaryDirectory() as tmp:
        for master,row in release['cells'].items():
            request = load(row['template'])
            if master != request['master']:
                raise ValueError('Final timing readback master differs')
            observed = {}
            work = Path(tmp)/master
            verify_final_dff_loads(library, request, row)
            final_async_timing(request, row, library, work/'async')
            if 'selectedAssertionEvidence' in request:
                from m02_async_output_arc import sta_assertion
                measured = load(row['characterization'])['measurement']['selectedAssertion']
                actual = sta_assertion(request, library, measured, work/'assertion')
                values = {key: actual[key] for key in ('delayPs', 'slewPs')}
                if any(value != row['selectedAssertionReadback'][key] for key, value in values.items()):
                    raise ValueError('Final asynchronous output timing differs for '+master)
                observed['assertionPs'] = values
            if 'dataReadback' in row:
                data = read_arcs(request,library,work/'data')['picoseconds']
                if data != row['dataReadback']['picoseconds']:
                    raise ValueError('Final backend data constraints differ for '+master)
                observed['dataPs'] = data
            if 'clockWidths' in row:
                folder = work/'clock'
                folder.mkdir(parents=True)
                observed['clockWidthPs'] = {level:probe(request,library,level,width,folder)
                                            for level,width in row['clockWidths']['openstaPs'].items()}
            if observed:
                cells[master] = observed
    return dict(liberty=ref(library),releaseCheck=release_check,cells=cells)


def verify_backend_views(library, inputs, *, physical=False):
    identity = experiment_identity(read(library/'receipt.json'))
    if {k:inputs[k] for k in ('coordinate','pointId','variables','admission') if k in inputs} != identity:
        raise ValueError('Ibex inputs differ from the library experiment identity')
    masters, site, files = verify_export(library)
    from m02_placement_stream import required, prepare, fixed_seven_track
    if required(library) or (fixed_seven_track(library)
            and (physical or inputs['views']['commonGds']['path'] == str(library/'placement-stream/common.gds'))):
        placed = prepare(library)
        path = Path(placed['stream']['path'])
        if inputs['views']['commonGds'] != placed['stream'] or inputs['resolved']['GDS_FILES'] != [str(path)]:
            raise ValueError('Ibex requires the placement-coordinate stream for this library')
        files['commonGds'] = path
    domain = inputs.get('bufferDomain')
    if domain:
        path = Path(domain['output']['path'])
        if derive(library, masters['BUF'], files['liberty'], path, create=False) != domain:
            raise ValueError('Clock buffer domain evidence differs')
        files['liberty'] = path
    from m02_archive_library_views import selected_release_templates
    selected = selected_release_templates(library)
    if bool(selected) != bool(inputs.get('releaseCheck')):
        raise ValueError('Backend release check differs from selected DFF templates')
    if selected:
        from m02_7t_dff_catalog import load
        from m02_publish_dff_release import read_sta_release, read_sta_pulse
        cells=read(library/'export/library-manifest.json')['selection']['cells']
        measurements={c['masterName']:c['evidence']['characterization']['sha256'] for c in cells}
        report=load(inputs['releaseCheck'])
        if (report['coordinate']!=inputs['coordinate'] or report['liberty']!=ref(files['liberty'])
                or set(report['cells'])!=set(selected)):
            raise ValueError('Backend timing checks differ from the selected Ibex library')
        for master,row in report['cells'].items():
            if row['template'] != selected[master][1]:
                raise ValueError('Backend release check used a different template for '+master)
            if row['characterization']['sha256']!=measurements[master]:
                raise ValueError('Backend release measurement differs from the selected cell')
            stored=load(row['characterization'])['measurement']
            from m02_clock_state_binding import parent_request as clock_parent
            from m02_release_state_binding import resolve
            publication,state = resolve(selected[master][2],stored)
            if state!=row.get('releaseState'):
                raise ValueError('Selected release-state source differs from backend')
            parent_request = {k:v for k,v in clock_parent(publication,stored).items() if k != 'asyncStateEvidence'}
            state_request = parent_request if 'stateDataEvidence' in parent_request else None
            full_request = {k:v for k,v in parent_request.items() if k != 'stateDataEvidence'}
            request = full_request
            if ('selectedAssertionEvidence' in request)!=('selectedAssertionReadback' in row):
                raise ValueError('Backend assertion coverage differs from selected DFF')
            if 'selectedAssertionEvidence' in request:
                from tempfile import TemporaryDirectory
                from m02_dff_selected_assertion_producer import verify as verify_assertion_event
                with TemporaryDirectory() as temp:
                    actual=verify_assertion_event({k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')},files['liberty'],stored,Path(temp))
                    expected=row['selectedAssertionReadback']
                    if (any(actual[k]!=expected[k] for k in ('slewPs','delayPs'))
                            or actual['log']['sha256']!=ref(Path(expected['log']['path']))['sha256']
                            or actual['log']['sha256']!=expected['log']['sha256']):
                        raise ValueError('Ibex library assertion readback differs from selected measurement')
                request={k:v for k,v in request.items() if k!='selectedAssertionEvidence'}
            if ('fullEventLoadEvidence' in request) != ('fullEventLoads' in row):
                raise ValueError('Backend full input loads differ from selected template')
            if 'fullEventLoadEvidence' in request:
                from m02_selected_full_load import verify as verify_full_load
                if verify_full_load(full_request,files['liberty'],stored)!=row['fullEventLoads']:
                    raise ValueError('Backend full input loads differ from selected DFF')
                request={k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
            if ('clockWidthEvidence' in request) != ('clockWidths' in row):
                raise ValueError('Backend clock width coverage differs from selected DFF')
            if 'clockWidthEvidence' in request:
                from m02_archive_library_views import selected_clock_widths
                if selected_clock_widths(full_request,files['liberty'],stored)!=row['clockWidths']:
                    raise ValueError('Backend clock widths differ from selected DFF')
                request={k:v for k,v in request.items() if k!='clockWidthEvidence'}
            if ('pairedClockEvidence' in request) != ('pairedClockReadback' in row):
                raise ValueError('Backend paired clock coverage differs from selected DFF')
            if 'pairedClockEvidence' in request:
                from m02_dff_paired_clock_producer import verify_paired
                clock = verify_paired(request, files['liberty'], stored)
                verify_clock_readback(request, files['liberty'], clock, row['pairedClockReadback'])
                request = {k:v for k,v in request.items() if k != 'pairedClockEvidence'}
            if ('wideAssertionEvidence' in request)!=('wideAssertionReadback' in row):
                raise ValueError('Backend wide assertion coverage differs from selected DFF')
            if 'wideAssertionEvidence' in request:
                from m02_dff_wide_assertion_producer import verify_wide
                from tempfile import TemporaryDirectory
                with TemporaryDirectory() as tmp:
                    observed=verify_wide(request,files['liberty'],stored,Path(tmp))
                prior=row['wideAssertionReadback']
                for field in ('delayPs','slewPs'):
                    if observed[field]!=prior[field]:
                        raise ValueError('Backend wide assertion differs from measured DFF')
                if ref(Path(prior['log']['path']))!=prior['log'] or observed['log']['sha256']!=prior['log']['sha256']:
                    raise ValueError('Backend wide assertion OpenSTA log differs')
                request={k:v for k,v in request.items() if k!='wideAssertionEvidence'}
            if ('extractedQuietEvidence' in request)!=('quietLeakageWatts' in row):
                raise ValueError('Backend leakage coverage differs from selected DFF')
            if 'extractedQuietEvidence' in request:
                from m02_dff_quiet_producer import verify_quiet
                if verify_quiet(request,files['liberty'],stored)!=row['quietLeakageWatts']:
                    raise ValueError('Backend leakage differs from measured DFF states')
                request={k:v for k,v in request.items() if k!='extractedQuietEvidence'}
            if ('extractedInputLoadEvidence' in request)!=('inputLoadPf' in row):
                raise ValueError('Backend input load check differs from selected DFF')
            if 'inputLoadPf' in row:
                from m02_archive_library_views import selected_loads
                from m02_dff_loaded_clock_producer import load_context
                if selected_loads(full_request,load_context(full_request,request),files['liberty'],stored)!=row['inputLoadPf']:
                    raise ValueError('Backend input load differs from measured capacitance')
                if ('normalPower' in load(request['extractedInputLoadEvidence'])) != ('normalPower' in row):
                    raise ValueError('Backend power coverage differs from selected DFF')
                if 'normalPower' in row:
                    from m02_dff_power_producer import verify_power
                    from m02_archive_library_views import verify_selected_dff_body
                    cell, = [c for c in cells if c['masterName']==master]
                    if verify_selected_dff_body(library,cell,files['liberty']) != row.get('normalPowerCellSha256'):
                        raise ValueError('Backend DFF body differs from checked cell')
                    if verify_power(request,files['liberty'],stored)!=row['normalPower']:
                        raise ValueError('Backend power differs from measured DFF events')
                request={k:v for k,v in request.items() if k!='extractedInputLoadEvidence'}
            if ('extractedPulseEvidence' in request)!=('pulseLog' in row):
                raise ValueError('Backend pulse check differs from selected DFF')
            if 'pulseLog' in row:
                pulse=stored['extractedPulse']
                pulse_log=Path(row['pulseLog']['path'])
                if ref(pulse_log)!=row['pulseLog'] or pulse['evidence']!=request['extractedPulseEvidence']:
                    raise ValueError('Backend pulse evidence changed')
                from m02_async_state_liberty import effective_pulse
                read_sta_pulse(pulse_log,request,effective_pulse(selected[master][2],stored))
            if ('extractedDataEvidence' in request)!=('dataReadback' in row):
                raise ValueError('Backend data check differs from selected DFF')
            if 'dataReadback' in row:
                from m02_read_dff_data_arcs import verify_data_readback
                verify_data_readback(state_request or request,stored,row['dataReadback'])
            if ('extractedClockEvidence' in request)!=('clockReadback' in row):
                raise ValueError('Backend clock check differs from the selected DFF')
            if 'clockReadback' in row:
                from m02_dff_clock_producer import verify_clock
                clock=stored['extractedClock']
                verify_clock({k:v for k,v in request.items() if k!='extractedAssertionEvidence'},files['liberty'],clock)
                verify_clock_readback(request, files['liberty'], clock, row['clockReadback'])
            if ('extractedAssertionEvidence' in request)!=('assertionReadback' in row):
                raise ValueError('Backend assertion check differs from selected DFF')
            if 'assertionReadback' in row:
                from m02_async_output_arc import verify_assertion
                from tempfile import TemporaryDirectory
                old=row['assertionReadback']
                if ref(Path(old['log']['path']))!=old['log']:
                    raise ValueError('Backend assertion log changed')
                with TemporaryDirectory() as tmp:
                    observed=verify_assertion(request,files['liberty'],stored,Path(tmp))
                    if (observed['log']['sha256']!=old['log']['sha256'] or
                            dict(observed,log=old['log'])!=old):
                        raise ValueError('Backend assertion readback differs from OpenSTA')
            measured=stored['extractedRelease']
            limits = dict(measured['passSeconds'],**(state['passSeconds'] if state else {}))
            if (measured['evidence']!=selected[master][2]['releaseEvidence']
                    or read_sta_release(Path(row['log']['path']),limits)!=row['seconds']):
                raise ValueError('Backend release values differ from selected measurements or OpenSTA')
            for field in ('log','template','characterization'):
                if ref(Path(row[field]['path']))!=row[field]:
                    raise ValueError('Backend release evidence changed: '+field)
    from m02_ibex_dff_power import derive as derive_power
    cells = read(library/'export/library-manifest.json')['selection']['cells']
    saved_power = inputs.get('dffEventPower')
    dest = Path(saved_power['output']['path']) if saved_power else None
    if derive_power(cells,files['liberty'],dest,create=False)!=saved_power:
        raise ValueError('Backend DFF event power selection differs')
    if dest is not None:
        files['liberty'] = dest
    for view, settings in (('liberty', ('LIB_FILES', 'BC_LIB_FILES', 'WC_LIB_FILES', 'TC_LIB_FILES')),
                           ('lef', ('SC_LEF',)), ('commonGds', ('GDS_FILES',))):
        expected = files[view]
        if inputs['views'][view] != ref(expected) or any(
                inputs['resolved'].get(setting) != [str(expected)] for setting in settings):
            raise ValueError('Ibex backend file differs from resolved inputs: '+view)
    if selected:
        timing = final_dff_timing(files['liberty'], inputs['releaseCheck'])
        if 'finalDffTiming' in inputs and timing != inputs['finalDffTiming']:
            raise ValueError('Final backend DFF timing differs from archived receipt')
    if physical:
        from m02_placement_stream import check_physical_ports
        check_physical_ports(library, files['commonGds'])
    return masters, site, files


def check_stream(executable, inventory, odb, gds, out):
    macro = ROOT/'evidence/acg-m02-ibex-stream-preflight-v1/stream-inventory.py'
    destination = out/'stream-inventory.json'
    subprocess.run([executable,'-b','-r',str(macro),'-rd','stream_files='+str(gds),
                    '-rd','masters='+str(inventory),'-rd','database='+str(odb),
                    '-rd','output='+str(destination)],check=True,timeout=120)
    report = read(destination)
    if report['issues'] or report['sources'] != [ref(gds)] or report['inputOdbSha256'] != ref(odb)['sha256']:
        raise ValueError('Mapped Ibex masters or physical export could not be verified')
    return destination


def execute_synthesis(out, command):
    reference = read(ROOT/'evidence/acg-m02-paired-real-run-v1/meta/reference-request.json')
    env = dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    configure_locked_python(reference['pythonExecutable'],out/'locked-bin',env)
    with (out/'synth.log').open('x') as log:
        subprocess.run(command,cwd=FLOW,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=600,check=True)


def prepare_views(library, out, masters, files, measured_buffer_domain):
    domain = None
    if measured_buffer_domain:
        backend = out/'backend.lib'
        domain = derive(library, masters['BUF'], files['liberty'], backend, create=True)
        files['liberty'] = backend
    from m02_archive_library_views import verify_release_arcs
    cells=read(library/'export/library-manifest.json')['selection']['cells']
    release_check=verify_release_arcs(library,cells,files['liberty'],out)
    release_inputs={'releaseCheck':release_check} if release_check else {}
    from m02_ibex_dff_power import derive as derive_power
    power_lib = out/'backend-event-power.lib'
    power = derive_power(cells,files['liberty'],power_lib,create=True)
    if power:
        release_inputs['dffEventPower'] = power
        files['liberty'] = power_lib
    if release_check:
        release_inputs['finalDffTiming'] = final_dff_timing(files['liberty'],release_check)
    return domain, release_inputs


def bind_text(path, content, resume):
    if resume:
        if path.read_bytes() != content.encode():
            raise ValueError(f"Prepared input differs: {path.name}")
    else:
        path.write_text(content)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--measured-buffer-domain',action='store_true')
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--resume-prepared',action='store_true',
                        help='Verify an existing prepared directory, then synthesize using the same inputs')
    args=parser.parse_args()
    library,out=args.library.resolve(),args.out.resolve()
    if not args.resume_prepared:
        out.mkdir()
    lock = os.open(out,os.O_DIRECTORY)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args,library,out)
    finally:
        os.close(lock)


def run(args,library,out):
    resume = args.resume_prepared
    if resume:
        if not args.prepare_only and any((out/name).exists() for name in ('work','synth.log','synthesis.json','locked-bin')):
            raise ValueError('Synthesis already started in this directory')
        recorded = read(out/'inputs.json')
        if recorded['receipt'] != ref(library/'receipt.json'):
            raise ValueError('Prepared library receipt differs')
        domain = recorded['bufferDomain']
        if args.measured_buffer_domain and not domain:
            raise ValueError('Prepared inputs lack the requested measured buffer domain')
        for binding,filename in ((domain,'backend.lib'),(recorded.get('dffEventPower'),'backend-event-power.lib')):
            if binding and binding['output']['path'] != str(out/filename):
                raise ValueError('Derived library belongs to a different preparation directory')
        if recorded.get('releaseCheck') and (recorded['releaseCheck']['path'] != str(out/'merged-release-check.json')
                                              or not recorded.get('finalDffTiming')):
            raise ValueError('Prepared inputs lack the final timing receipt for this directory')
        masters,site,files=verify_backend_views(library,recorded)
        release_inputs={k:recorded[k] for k in ('releaseCheck','dffEventPower','finalDffTiming') if k in recorded}
    else:
        masters,site,files=verify_export(library)
        from m02_placement_stream import required, prepare, fixed_seven_track
        if required(library) or fixed_seven_track(library):
            files['commonGds'] = Path(prepare(library)['stream']['path'])
        domain,release_inputs=prepare_views(library,out,masters,files,args.measured_buffer_domain)
    control=ROOT/'evidence/acg-m02-paired-real-run-v1'
    reference=read(control/'meta/reference-request.json')
    expected=read(control/'native-finish-check/official-placement-config-replay.json')['conditions']
    latch=out/'latch-map.v'
    bind_text(latch,f"""module $_DLATCH_N_(input E, input D, output Q);
  {masters['LATCH_N']} _TECHMAP_REPLACE_ (.D(D),.GATE_N(E),.Q(Q));
endmodule
module $_DLATCH_P_(input E, input D, output Q);
  wire EN;
  {masters['INV']} _TECHMAP_INV_ (.A(E),.Y(EN));
  {masters['LATCH_N']} _TECHMAP_REPLACE_ (.D(D),.GATE_N(EN),.Q(Q));
endmodule
""",resume)
    variables = dict(reference['makeVariables'])
    for k in ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES'):
        variables[k]=str(files['liberty'])
    variables.update(SC_LEF=str(files['lef']),GDS_FILES=str(files['commonGds']),PLACE_SITE=site,
                     LATCH_MAP_FILE=str(latch),CLKGATE_MAP_FILE='',ADDER_MAP_FILE='',
                     TIEHI_CELL_AND_PORT=masters['TIEHI']+' HI',TIELO_CELL_AND_PORT=masters['TIELO']+' LO',
                     MIN_BUF_CELL_AND_PORTS=masters['BUF']+' A Y',ABC_DRIVER_CELL=masters['BUF'],
                     WORK_HOME=str(out/'work'),FLOW_VARIANT='m02',NUM_CORES='1')
    keys=(*PAIR_CONDITION_KEYS,'SDC_FILE','LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES','SC_LEF',
          'GDS_FILES','PLACE_SITE','LATCH_MAP_FILE','TIEHI_CELL_AND_PORT','TIELO_CELL_AND_PORT','MIN_BUF_CELL_AND_PORTS','ABC_DRIVER_CELL')
    mk=out/'capture.mk'
    bind_text(mk,''.join('$(info M02_'+key+'=$('+key+'))\n' for key in keys)+'.PHONY: m02-capture\nm02-capture:\n\t@true\n',resume)
    cmd=[reference['makeExecutable']['path'],'--no-print-directory','-C',str(FLOW),'-f','Makefile',*(k+'='+str(v) for k,v in sorted(variables.items()))]
    capture=subprocess.run([*cmd,'-f',str(mk),'m02-capture'],check=True,text=True,capture_output=True,timeout=60)
    resolved={k:v.split() for k,v in (line[4:].split('=',1) for line in capture.stdout.splitlines() if line.startswith('M02_'))}
    if set(resolved)!=set(keys) or design_conditions(resolved)!=expected:
        raise ValueError('Resolved Ibex RTL or placement conditions differ from reference')
    if any(resolved[k]!=str(variables[k]).split() for k in keys if k not in PAIR_CONDITION_KEYS):
        raise ValueError('Resolved synthesis settings differ from requested library')
    if ref(Path(resolved['SDC_FILE'][0]))['sha256']!=reference['renderedSdc']['sha256']:
        raise ValueError('Resolved clock constraints differ from reference')
    inputs=dict(**experiment_identity(read(library/'receipt.json')),receipt=ref(library/'receipt.json'),
         cells=masters,bufferDomain=domain,**release_inputs,views={k:ref(v) for k,v in files.items()},resolved=resolved,conditions=expected,command=[*cmd,'synth'])
    if resume:
        if recorded != inputs:
            raise ValueError('Prepared synthesis settings differ from the resolved inputs')
    else:
        save(out/'inputs.json',inputs)
    if args.prepare_only:
        return
    env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    spec = reference['pythonExecutable']
    if ref(Path(spec['path'])) != spec:
        raise ValueError('Frozen Ibex interpreter has changed')
    if Path(sys.executable).resolve() == Path(spec['path']).resolve():
        execute_synthesis(out,[*cmd,'synth'])
    else:
        # Library characterization and native ORFS use different Python environments.
        subprocess.run([spec['path'],'-c',
                        'import sys; from pathlib import Path; from m02_ibex_synthesis_from_export import execute_synthesis; '
                        'execute_synthesis(Path(sys.argv[1]),sys.argv[2:])',
                        str(out),*cmd,'synth'],cwd=Path(__file__).resolve().parent,check=True)
    env['PATH'] = str(out/'locked-bin') + os.pathsep + env['PATH']
    netlist,=(out/'work/results').glob('*/*/m02/1_2_yosys.v')
    odb = netlist.with_name('1_synth.odb')
    inventory = out/'master-counts.tsv'
    audit = out/'check-mapped.tcl'
    audit.write_text('read_db {'+str(odb)+'}\nset counts [dict create]\n'
        'foreach inst [[ord::get_db_block] getInsts] {dict incr counts [[$inst getMaster] getName]}\n'
        'set fd [open {'+str(inventory)+'} w]\ndict for {cell count} $counts {puts $fd "$cell\t$count"}\nclose $fd\nexit\n')
    with (out/'mapped-check.log').open('w') as log:
        subprocess.run([variables['OPENROAD_EXE'],'-exit',str(audit)],stdout=log,stderr=subprocess.STDOUT,env=env,timeout=90,check=True)
    counts = {name:int(count) for name,count in (line.split() for line in inventory.read_text().splitlines())}
    if not counts or set(counts)-set(masters.values()) or not counts.get(masters['DFF_RESET']):
        raise ValueError('Ibex database contains unmapped or unexpected cells')
    physical = check_stream(variables['KLAYOUT_EXE'], inventory, odb, files['commonGds'], out)
    verify_backend_views(library,read(out/'inputs.json'))
    save(out/'synthesis.json',dict(streamInventory=ref(physical),netlist=ref(netlist),database=ref(odb),masterCounts=counts,log=ref(out/'synth.log'),inputs=ref(out/'inputs.json')))


if __name__=='__main__':
    main()
