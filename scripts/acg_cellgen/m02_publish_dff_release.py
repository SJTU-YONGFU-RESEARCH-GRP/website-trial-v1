"""Publish measured DFF release constraints and read them back from platform storage with OpenSTA."""
import argparse
from m02_platform_environment import platform_env
import contextlib
import fcntl
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from dff_producer import ref, require, sha
from m02_7t_dff_catalog import load, read, save
from m02_dff_release_constraints import constraints
from m02_verify_latch_publication import published_extraction

TOOLS=Path(__file__).resolve().parent


def sta_readback(request,library,expected_seconds,fixture):
    fixture.mkdir(exist_ok=True)
    pins=request['pins']
    require(all(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',pins[k]) for k in ('CLK','D','async','Q')),
            'unsupported Verilog test pin')
    (fixture/'probe.v').write_text(f"module probe(input CLK, D, A, output Q);\n{request['master']} u("+
        ','.join(f'.{pins[k]}({v})' for k,v in [('CLK','CLK'),('D','D'),('async','A'),('Q','Q')])+');\nendmodule\n')
    script='''read_liberty $::env(M02_STA_LIBERTY)
read_verilog probe.v
link_design probe
create_clock -name t -period 10 [get_ports CLK]
set_input_delay -clock t 1 [get_ports A]
foreach mode {max min} {
    report_checks -from [get_ports A] -to [get_pins u/$::env(M02_STA_CONTROL)] -path_delay $mode -format full_clock -digits 6
}
exit
'''
    (fixture/'probe.tcl').write_text(script)
    log=fixture/'opensta.log'
    with log.open('w') as f:
        subprocess.run(['sta','-no_init','-exit','probe.tcl'],cwd=fixture,env=dict(os.environ,
            M02_STA_LIBERTY=str(library),M02_STA_CONTROL=pins['async']),stdout=f,stderr=subprocess.STDOUT,check=True,timeout=30)
    return read_sta_release(log,expected_seconds),log


def read_sta_release(log,expected_seconds):
    text=log.read_text()
    require('Error:' not in text,'OpenSTA readback failed')
    observed={}
    for kind,expected in expected_seconds.items():
        require(f'({kind} check against rising-edge clock t)' in text,'missing OpenSTA asynchronous endpoint')
        delta,=re.findall(r'^\s*([-+.\d]+)\s+[-+.\d]+\s+library '+kind+r' time\s*$',text,re.M)
        # For recovery STA subtracts the library constraint when calculating required time.
        seconds=float(delta)*1e-9*(-1 if kind=='recovery' else 1)
        require(math.isclose(seconds,expected,abs_tol=0.51e-15,rel_tol=0),'STA reads different '+kind)
        observed[kind]=seconds
    return observed


def sta_pulse_readback(request,library,measurement,fixture):
    script=fixture/'pulse.tcl'
    script.write_text("""read_liberty $::env(M02_STA_LIBERTY)
read_verilog probe.v
link_design probe
create_clock -name pulse -period 2 -waveform {0 1.99} [get_ports A]
report_check_types -min_pulse_width -verbose -digits 6
exit
""")
    log=fixture/'pulse-opensta.log'
    with log.open('w') as f:
        subprocess.run(['sta','-no_init','-exit',script.name],cwd=fixture,env=dict(os.environ,
            M02_STA_LIBERTY=str(library)),stdout=f,stderr=subprocess.STDOUT,check=True,timeout=30)
    read_sta_pulse(log,request,measurement)
    return ref(log)


def read_sta_pulse(log,request,measurement):
    text=log.read_text()
    value,=re.findall(r'^\s*([.\d]+)\s+required pulse width \(low\)$',text,re.M)
    require('Error:' not in text and 'Pin: u/'+request['pins']['async']+'\n' in text
            and abs(float(value)*1000-measurement['passPs'])<0.001
            and re.search(r'^\s*0\.010000\s+actual pulse width$',text,re.M) and 'slack (VIOLATED)' in text,
            'OpenSTA pulse endpoint or width differs')


def check(out, *, verify_existing=False):
    request=read(out/'request.json')
    full_request=request
    assertion_request={k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
    request={k:v for k,v in request.items() if k!='selectedAssertionEvidence'}
    request={k:v for k,v in request.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
    width_request=request
    request={k:v for k,v in request.items() if k!='clockWidthEvidence'}
    paired_request=request
    request={k:v for k,v in request.items() if k!='pairedClockEvidence'}
    wide_request=request
    request={k:v for k,v in request.items() if k!='wideAssertionEvidence'}
    quiet_request=request
    request={k:v for k,v in request.items() if k!='extractedQuietEvidence'}
    original_request=request
    request={k:v for k,v in request.items() if k!='extractedInputLoadEvidence'}
    result=read(out/'producer/result.json')
    measurement=constraints({k:v for k,v in request.items() if k not in ('extractedPulseEvidence','extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence')})
    require(result['measurement']['extractedRelease']==measurement,'producer release readback differs')
    receipt=read(out/'workflow/receipt.json')
    stages=receipt['workflow']['stages']
    require(receipt['workflow']['status']=='awaiting-qualification' and
            [s['kind'] for s in stages]==['generate','model-variant','lef','pv','char-bridge'] and
            all(s['status']=='succeeded' for s in stages),'incomplete DFF workflow')
    storage=Path(receipt['storageRoot']).resolve(strict=True)
    outputs={}
    for stage in stages:
        for item in stage['artifacts']:
            p=(storage/item['relativePath']).resolve(strict=True)
            require(storage in p.parents and sha(p)==item['sha256']==item['storedSha256'],'stored DFF artifact differs')
            outputs.setdefault(item['role'],[]).append(p)
    library,=outputs['liberty']
    characterization,=outputs['characterization']
    stored=read(characterization)
    require(stored['accepted'] and stored['records']==result['records'] and
            stored['measurement']==result['measurement'] and stored['request']['sha256']==sha(out/'request.json')
            and sha(library)==sha(out/'producer/candidate.lib'),'platform DFF release differs from producer')
    archived = out/'sta-readback'
    workspace = tempfile.TemporaryDirectory() if verify_existing else contextlib.nullcontext(archived)
    with workspace as directory:
        fixture = Path(directory)
        def stored_log(binding):
            original = ref(archived/Path(binding['path']).name)
            require(original['sha256']==binding['sha256'],'archived OpenSTA output differs from replay')
            return original
        observed,log=sta_readback(request,library,measurement['passSeconds'],fixture)
        checked=dict(platform=ref(out/'workflow/receipt.json'),liberty=ref(library),
            characterization=ref(characterization),verifiedArtifactCount=sum(map(len,outputs.values())),
            **published_extraction(request,outputs),
            openstaLog=stored_log(ref(log)),openstaConstraintsSeconds=observed,measurement=measurement)
        if 'selectedAssertionEvidence' in assertion_request:
            from m02_dff_selected_assertion_producer import verify
            observed=verify(assertion_request,library,stored['measurement'],fixture/'selected-assertion')
            original=ref(archived/'selected-assertion/sta/assertion.log')
            require(original['sha256']==observed['log']['sha256'],'Archived assertion replay differs')
            checked['selectedAssertionReadback']=dict(observed,log=original)
        if 'charManifest' in outputs:
            manifest_file,=outputs['charManifest']
            manifest=read(manifest_file)
            require(stored['manifest']['sha256']==sha(manifest_file)
                    and manifest['schemaVersion']=='acg.dff-producer-manifest.v1'
                    and manifest['producer']==stored['producer']==result['producer']
                    and manifest['inputRequest']['sha256']==sha(out/'request.json')
                    and manifest['outputs']['liberty']['sha256']==sha(library),
                    'Stored DFF measurement manifest differs from the producer, request or published Liberty')
            checked['publishedManifest']=ref(manifest_file)
        if 'extractedPulseEvidence' in request:
            from m02_verify_async_pulse import verify_sweep
            original={k:v for k,v in request.items() if k not in ('releaseEvidence','extractedPulseEvidence','extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence')}
            pulse=verify_sweep(original,request['extractedPulseEvidence'])
            require(stored['measurement']['extractedPulse']==pulse,'stored pulse evidence differs')
            checked.update(pulse=pulse,pulseOpensta=stored_log(sta_pulse_readback(request,library,pulse,fixture)))
        if 'extractedDataEvidence' in request:
            from m02_read_dff_data_arcs import read_arcs, verify_data_readback
            observed_data=read_arcs(request,library,fixture/'data')
            data=verify_data_readback(request,stored['measurement'],observed_data)
            data_log=ref(archived/'data/opensta.log')
            require(data_log['sha256']==observed_data['log']['sha256'],'Archived data readback differs')
            observed_data['log']=data_log
            checked.update(extractedData=data,dataReadback=observed_data)
        if 'extractedClockEvidence' in request:
            from m02_dff_clock_producer import verify_clock
            from m02_check_dff_clock_output import sta_clock_readback
            measured=stored['measurement']['extractedClock']
            checked['extractedClock']=verify_clock({k:v for k,v in request.items() if k!='extractedAssertionEvidence'},library,measured)
            clock=sta_clock_readback(request,library,measured,fixture)
            clock['log']=stored_log(clock['log'])
            checked['clockReadback']=clock
        if 'pairedClockEvidence' in paired_request:
            from m02_dff_paired_clock_producer import verify_paired
            from m02_check_dff_clock_output import sta_clock_readback
            measured=verify_paired(paired_request,library,stored['measurement'])
            clock=sta_clock_readback(request,library,measured,fixture)
            clock['log']=stored_log(clock['log'])
            checked['pairedClockReadback']=clock
        if 'wideAssertionEvidence' in wide_request:
            from m02_dff_wide_assertion_producer import verify_wide
            observed=verify_wide(wide_request,library,stored['measurement'],fixture/'wide-assertion')
            original=ref(archived/'wide-assertion/assertion.log')
            require(original['sha256']==observed['log']['sha256'],'Archived wide assertion differs')
            checked['wideAssertionReadback']=dict(observed,log=original)
        if 'extractedAssertionEvidence' in request:
            from m02_async_output_arc import verify_assertion
            observed=verify_assertion(request,library,stored['measurement'],fixture/'assertion')
            archived_log=ref(archived/'assertion/assertion.log')
            require(archived_log['sha256']==observed['log']['sha256'],'Assertion readback differs')
            checked['assertionReadback']=dict(observed,log=archived_log)
    if 'extractedInputLoadEvidence' in original_request:
        from m02_archive_library_views import selected_loads
        from m02_dff_loaded_clock_producer import load_context
        original_request=load_context(paired_request,original_request)
        checked['inputLoadPf']=selected_loads(full_request,original_request,library,stored['measurement'])
        if 'normalPower' in load(original_request['extractedInputLoadEvidence']):
            from m02_dff_power_producer import verify_power
            checked['normalPower']=verify_power(original_request,library,stored['measurement'])
    if 'extractedQuietEvidence' in quiet_request:
        from m02_dff_quiet_producer import verify_quiet
        from m02_read_selected_dff_leakage import compare
        compare(quiet_request,library)
        checked['quietLeakageWatts']=verify_quiet(quiet_request,library,stored['measurement'])
    if 'clockWidthEvidence' in width_request:
        from m02_dff_clock_width_producer import verify
        if 'selectedAssertionEvidence' in assertion_request or 'fullEventLoadEvidence' in full_request:
            from m02_archive_library_views import selected_clock_widths
            checked['clockWidths']=selected_clock_widths(full_request,library,stored['measurement'])
        else:
            checked['clockWidths']=verify(width_request,library,stored['measurement'])
    if 'fullEventLoadEvidence' in full_request:
        from m02_selected_full_load import verify
        checked['fullEventLoads']=verify(full_request,library,stored['measurement'])
    if 'pairedEventPower' in result['measurement'] or stored.get('pairedViews'):
        from m02_dff_full_power_view import build
        from m02_ibex_finish_from_floorplan import checked as bound_file
        require(stored.get('pairedViews') is True and 'fullEventLoadEvidence' in full_request
                and result['measurement']['pairedEventPower']==dict(source=full_request['fullEventLoadEvidence'],events=36),
                'incomplete paired event power')
        compare_file,=outputs['pathComparison']
        pair=read(compare_file)
        require(pair['requestSha256']==sha(out/'request.json') and pair['master']==full_request['master']
                and pair['loadEvidenceSha256']==full_request['fullEventLoadEvidence']['sha256']
                and pair['selectedLibertySha256']==sha(library) and pair['eligibleForFlow'] is False
                and manifest['pathComparison']['comparison']['sha256']==sha(compare_file),'incorrect paired power identity')
        selected={'comparison':ref(compare_file)}
        with tempfile.TemporaryDirectory() as tmp:
            views=Path(tmp)/'views'
            build(bound_file(full_request['fullEventLoadEvidence']),full_request['master'],views)
            proof=read(views/'verification.json')
            require(pair['relativeDifferences']==proof['relativeEnergyDifferences'],'different paired event energies')
            for side,role in [('direct','directLiberty'),('independent','independentLiberty')]:
                published,=outputs[role]
                row=proof['views'][side]
                expected_sha=row['liberty']['sha256']
                if 'selectedQuietEvidence' in full_request:
                    from m02_dff_selected_quiet_producer import sources
                    from m02_selected_dff_quiet_views import render
                    import hashlib
                    from m02_selected_full_load import paired_parent
                    parent=paired_parent(full_request)
                    _,_,quiet_rows=sources(parent)
                    expected=render(parent,bound_file(row['liberty']).read_text(),quiet_rows[side])
                    if parent!=full_request:
                        from m02_dff_clock_width_view import add_width
                        for level,bound in load(full_request['clockWidthEvidence'])['bounds'].items():
                            expected=add_width(expected,full_request,level,bound['failPassPs'][1])
                    expected_sha=hashlib.sha256(expected.encode()).hexdigest()
                require(sha(published)==expected_sha==manifest['pathComparison'][side]['sha256']
                        ==pair['views'][side]['sha256'] and pair['pathRecords'][side]
                        =={k:v['joules'] for k,v in row['events'].items()}, 'published event-power view differs')
                selected[side]=ref(published)
        checked['pairedEventPower']=selected
    path=out/'published-check.json'
    if verify_existing:
        archived_check = read(path)
        # Earlier receipts covered the geometry attachment in their workflow artifact inventory.
        if 'extractionGeometry' not in archived_check.get('publishedExtraction', {}):
            checked.get('publishedExtraction', {}).pop('extractionGeometry', None)
        require(archived_check==checked,'existing DFF publication differs from recomputed evidence')
        return ref(path)
    return save(path,checked)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--catalog',type=Path)
    source=parser.add_mutually_exclusive_group()
    source.add_argument('--request',type=Path,help='Acquire both measured paths for this coordinate before publishing')
    source.add_argument('--cell',help='Acquire the measured template selected by this catalog entry and --scale')
    parser.add_argument('--scale',choices=('0.95','1.05'))
    parser.add_argument('--reuse-direct',type=Path,help='Reuse verified direct waveforms when acquiring')
    parser.add_argument('--reuse-libcharx',type=Path,help='Reuse verified LibCharX waveforms when acquiring')
    source.add_argument('--direct',type=Path)
    parser.add_argument('--libcharx',type=Path)
    pulse_source=parser.add_mutually_exclusive_group()
    pulse_source.add_argument('--pulse',type=Path,help='Bind an extracted async pulse sweep to the selected DFF')
    pulse_source.add_argument('--measure-pulse',action='store_true',help='Acquire and verify a pulse sweep using the selected DFF request')
    evidence_type=parser.add_mutually_exclusive_group()
    parser.add_argument('--paired-event-power',action='store_true',help='Publish both measured 36-event power views, optionally adding --full-event-loads in the same workflow')
    evidence_type.add_argument('--select-event-power',action='store_true',help='Select the full measured power table in the published DFF Liberty')
    evidence_type.add_argument('--selected-quiet',type=Path,help='Publish twelve measured states on both selected event-power views')
    evidence_type.add_argument('--full-event-loads',type=Path,help='Publish three DFF input loads from 36 replayed events')
    evidence_type.add_argument('--clock-widths',type=Path,help='Publish repeated clock pulse width bounds from a verified view')
    evidence_type.add_argument('--paired-clock',type=Path,help='Publish paired clock delay and slew verified with both relaxed data fixtures')
    evidence_type.add_argument('--selected-assertion',type=Path,help='Extend selected timing with a replayed asynchronous event')
    evidence_type.add_argument('--wide-assertion',type=Path,help='Extend the selected timing release with two verified wide control pulses')
    evidence_type.add_argument('--quiet-leakage',type=Path,help='Publish all twelve remeasured states from a verified leakage view')
    evidence_type.add_argument('--normal-power',type=Path,help='Publish sixteen verified normal events, their power tables and both pin loads')
    evidence_type.add_argument('--input-load',type=Path,help='Add authenticated D or CLK input loads to an existing coordinate')
    parser.add_argument('--data-index',type=Path,help='Publish all four replayed D-input arcs of the selected exported DFF')
    parser.add_argument('--assertion-from-pulse',action='store_true',help='Publish asynchronous control-to-Q delays and output transitions from the selected pulse sweep')
    parser.add_argument('--clock-from-data',action='store_true',help='Also measure and publish clock-to-Q delays and slews from relaxed data samples')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--check-only',action='store_true')
    mode.add_argument('--resume-publication',action='store_true',
                      help='Finish storage and selection checks from the existing workflow receipt')
    args=parser.parse_args()
    out=args.output.resolve()
    if args.resume_publication:
        if any(value for key,value in vars(args).items() if key not in ('output','resume_publication')):
            parser.error('--resume-publication takes only the existing publication directory')
        finish_publication(out)
        return
    if args.check_only:
        print(json.dumps(check(out,verify_existing=True)))
        return
    if not args.catalog or not (args.request or args.cell or args.direct):
        parser.error('publication requires --catalog and one of --request, --cell or --direct')
    if args.libcharx and not args.direct:
        parser.error('--libcharx reuses a completed measurement and requires --direct')
    catalog=args.catalog.resolve()
    if bool(args.scale)!=bool(args.cell):
        parser.error('--scale and --cell must be supplied together')
    if args.direct and (args.reuse_direct or args.reuse_libcharx):
        parser.error('waveform reuse requires acquisition with --request or --cell')
    if args.clock_from_data and not args.data_index:
        parser.error('--clock-from-data requires --data-index')
    if args.data_index and (not args.cell or args.measure_pulse or args.pulse or args.direct or args.reuse_direct or args.reuse_libcharx):
        parser.error('--data-index extends an existing --cell and --scale publication')
    if args.assertion_from_pulse and not args.cell:
        parser.error('--assertion-from-pulse requires --cell and --scale')
    if (args.selected_assertion or args.paired_event_power or args.full_event_loads or args.clock_widths or args.paired_clock or args.input_load or args.normal_power or args.quiet_leakage or args.wide_assertion) and not args.cell:
        parser.error('DFF evidence publication requires --cell and --scale')
    if args.paired_event_power and any((args.clock_widths,args.paired_clock,args.input_load,args.normal_power,
                                        args.quiet_leakage,args.wide_assertion)):
        parser.error('--paired-event-power can only be combined with --full-event-loads')
    if args.select_event_power and (not args.cell or any((args.paired_event_power,args.data_index,args.assertion_from_pulse,
            args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx,args.clock_from_data))):
        parser.error('--select-event-power requires only the selected --cell and --scale')
    if args.selected_quiet and not args.cell:
        parser.error('--selected-quiet requires --cell and --scale')
    if args.cell:
        rows=[e for e in read(catalog/'experimental-catalog.json')['cells'] if e['id']==args.cell
              and e['function'] in ('DFF_RESET','DFF_SET')]
        require(len(rows)==1,'expected a unique DFF catalog entry')
        selected=load(rows[0]['config'])['charRuntime']['coordinateTemplates'][args.scale]
        template=load(selected)
        require(template['master']==rows[0]['master'] and template['function']==rows[0]['function']
                and template['sourceProvenance']['thresholdVariant']['scale']==args.scale,
                'catalog DFF measurement identity differs')
        if args.select_event_power:
            require('selectedQuietEvidence' in template and 'fullEventLoadEvidence' in template,
                    'Selected event power requires a published DFF with paired power and measured leakage')
            publish(template,catalog,rows[0],out,'m02_dff_selected_event_producer.py')
            return
        if args.selected_assertion:
            if any((args.paired_event_power,args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,
                    args.reuse_direct,args.reuse_libcharx,args.clock_from_data)):
                parser.error('--selected-assertion extends an existing selected timing publication')
            require('selectedAssertionEvidence' not in template,'Selected assertion already published')
            template['selectedAssertionEvidence']=ref(args.selected_assertion.resolve(strict=True))
            publish(template,catalog,rows[0],out,'m02_dff_selected_assertion_producer.py')
            return
        if args.selected_quiet:
            require('selectedQuietEvidence' not in template and 'fullEventLoadEvidence' in template,
                    'Expected a measured event-power parent')
            template['selectedQuietEvidence']=ref(args.selected_quiet.resolve(strict=True))
            publish(template,catalog,rows[0],out,'m02_dff_selected_quiet_producer.py')
            return
        if args.full_event_loads or args.paired_event_power:
            if any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx,args.clock_from_data)):
                parser.error('full-event publication extends an existing measured release')
            if args.full_event_loads:
                require('fullEventLoadEvidence' not in template,'full event loads already published')
                template['fullEventLoadEvidence']=ref(args.full_event_loads.resolve(strict=True))
            require('fullEventLoadEvidence' in template,'paired event power requires a full-load DFF')
            from m02_dff_full_load_producer import inputs
            inputs(template)
            producer='m02_dff_paired_power_producer.py' if args.paired_event_power else 'm02_dff_full_load_producer.py'
            if 'selectedAssertionEvidence' in template:
                require(args.paired_event_power,'Selected assertion event publication requires both power views')
                producer='m02_dff_assertion_event_producer.py'
            publish(template,catalog,rows[0],out,producer)
            return
        if args.clock_widths:
            if any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx,args.clock_from_data)):
                parser.error('--clock-widths extends an existing measured release')
            require('clockWidthEvidence' not in template,'clock widths already published')
            template['clockWidthEvidence']=ref(args.clock_widths.resolve(strict=True))
            producer=('m02_dff_paired_width_producer.py' if 'selectedQuietEvidence' in template
                      else 'm02_dff_clock_width_producer.py')
            publish(template,catalog,rows[0],out,producer)
            return
        if args.paired_clock:
            if any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx)):
                parser.error('--paired-clock extends an existing measured data release')
            require('extractedDataEvidence' in template and 'extractedClockEvidence' not in template and 'pairedClockEvidence' not in template,
                    'Selected DFF must have measured data constraints and an unpublished clock')
            template['pairedClockEvidence']=ref(args.paired_clock.resolve(strict=True))
            publish(template,catalog,rows[0],out,'m02_dff_paired_clock_producer.py')
            return
        if args.wide_assertion:
            if any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx)):
                parser.error('--wide-assertion extends an existing timing release')
            require('wideAssertionEvidence' not in template,'Wide-pulse assertion already published')
            from m02_dff_wide_assertion_producer import measurement
            template['wideAssertionEvidence']=ref(args.wide_assertion.resolve(strict=True))
            measurement(template)
            publish(template,catalog,rows[0],out,'m02_dff_wide_assertion_producer.py')
            return
        if args.quiet_leakage:
            if any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx)):
                parser.error('--quiet-leakage extends an existing timing and power release')
            require('extractedQuietEvidence' not in template,'Quiet-state evidence already published')
            from m02_dff_quiet_producer import measured
            template['extractedQuietEvidence']=ref(args.quiet_leakage.resolve(strict=True))
            measured(template)
            publish(template,catalog,rows[0],out,'m02_dff_quiet_producer.py')
            return
        if args.input_load or args.normal_power:
            if (not template.get('releaseEvidence')
                    or any((args.data_index,args.assertion_from_pulse,args.pulse,args.measure_pulse,args.reuse_direct,args.reuse_libcharx))):
                parser.error('--input-load extends the selected published timing without other timing changes')
            if args.normal_power:
                from m02_dff_power_producer import bind
                bound=bind(args.normal_power.resolve(strict=True))
                binding_file=out.with_name(out.name+'-load-binding.json')
                if binding_file.exists():
                    require(read(binding_file)==bound,'Existing power binding differs')
                else:
                    save(binding_file,bound)
                binding=ref(binding_file)
            else:
                binding=ref(args.input_load.resolve(strict=True))
            if template.get('extractedInputLoadEvidence'):
                from m02_dff_input_load import verify_extension
                verify_extension(template['extractedInputLoadEvidence'],binding)
            template['extractedInputLoadEvidence']=binding
            producer=('m02_dff_power_producer.py' if 'normalPower' in load(binding) else 'm02_dff_load_producer.py')
            if 'pairedClockEvidence' in template:
                producer='m02_dff_loaded_clock_producer.py'
            publish(template,catalog,rows[0],out,producer)
            return
        if template.get('releaseEvidence'):
            # Extend this exact published coordinate without substituting a replay from another path.
            require(args.data_index or args.assertion_from_pulse or ((args.pulse or args.measure_pulse) and not template.get('extractedPulseEvidence')),
                    'selected coordinate already has release evidence; a new pulse measurement is required')
            require(not (args.reuse_direct or args.reuse_libcharx or args.libcharx),
                    'published coordinate selects its own release measurements')
            release=template['releaseEvidence']
            require(set(release)=={'direct','libcharx'},'published dual release evidence required')
            if args.data_index:
                require('extractedDataEvidence' not in template,'Data timing already published')
                if template.get('extractedPulseEvidence'):
                    args.pulse=Path(template['extractedPulseEvidence']['path'])
            if args.assertion_from_pulse:
                require('extractedAssertionEvidence' not in template,'Assertion already published')
                if template.get('extractedPulseEvidence'):
                    require(not args.measure_pulse and (not args.pulse or args.pulse.resolve()==Path(template['extractedPulseEvidence']['path'])),
                            'Existing pulse sweep must be preserved')
                    args.pulse=Path(template['extractedPulseEvidence']['path'])
            base={k:v for k,v in template.items() if k not in ('releaseEvidence','extractedPulseEvidence','extractedDataEvidence','extractedClockEvidence','extractedAssertionEvidence')}
            for binding in release.values():
                require(load(load(binding)['request'])==base,'published release selects a different DFF request')
            args.direct=Path(release['direct']['path'])
            args.libcharx=Path(release['libcharx']['path'])
        else:
            args.request=Path(selected['path'])
    if args.request:
        from m02_dff_release_crosscheck import run
        # Keep acquisition records in a sibling so a partial acquisition can resume.
        acquired=out.with_name(out.name+'-measurements')
        paired=run(args.request.resolve(),acquired,10,dict(direct=args.reuse_direct,libcharx=args.reuse_libcharx))
        require(paired['status']=='SIGNED_RECOVERY_AND_REMOVAL_VERIFIED','paired recovery and removal required')
        args.direct=acquired/'direct/result.json'
        args.libcharx=acquired/'libcharx/result.json'
    original_ref=read(args.direct)['request']
    request=load(original_ref)
    if args.measure_pulse:
        from m02_measure_async_pulse import measure
        from m02_verify_async_pulse import verify_sweep
        pulse_dir=out.with_name(out.name+'-pulse-measurements')
        pulse_dir.mkdir(exist_ok=True)
        with (pulse_dir/'acquisition.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            results=list(pulse_dir.glob('run-*/result.json'))
            if not results:
                measure(Path(original_ref['path']),pulse_dir)
                results=list(pulse_dir.glob('run-*/result.json'))
            require(len(results)==1,'Ambiguous pulse measurement in the acquisition directory')
            args.pulse=results[0]
            if read(args.pulse)['status']=='unbracketed':
                from m02_pulse_recapture import resolve
                calibrated=pulse_dir/'reference-capture'
                candidates=list(calibrated.glob('run-*/result.json'))
                require(len(candidates)<=1,'Ambiguous calibrated pulse measurement')
                args.pulse=candidates[0] if candidates else resolve(args.pulse,calibrated)
            verify_sweep(request,ref(args.pulse))
    request['releaseEvidence']={'direct':ref(args.direct)}
    if args.libcharx:
        request['releaseEvidence']['libcharx']=ref(args.libcharx)
    constraints(request)
    producer='dff_producer.py'
    if args.pulse:
        from m02_verify_async_pulse import verify_sweep
        original={k:v for k,v in request.items() if k!='releaseEvidence'}
        request['extractedPulseEvidence']=ref(args.pulse.resolve())
        verify_sweep(original,request['extractedPulseEvidence'])
        producer='m02_dff_pulse_producer.py'
    entry,=[e for e in read(catalog/'experimental-catalog.json')['cells'] if e['master']==request['master']]
    current=load(entry['config'])['charRuntime']
    if any('extractedPulseEvidence' in load(t) for t in current.get('coordinateTemplates',{}).values()):
        producer='m02_dff_pulse_producer.py'
    if args.data_index:
        from m02_dff_data_producer import ARCS, data_proof
        index=read(args.data_index)
        cell=request['function'][4:].lower()
        binding=index['cells'][cell]['request']
        require(load(binding)==request,'Acquisition and selected DFF request differ')
        names={arc:index['arcs'][cell+'-'+arc]['result'] for arc in sorted(ARCS)}
        request['extractedDataEvidence']=dict(baseRequest=binding,arcs=names)
        data_proof(request)
    if args.data_index or any('extractedDataEvidence' in load(t) for t in current.get('coordinateTemplates',{}).values()):
        producer='m02_dff_data_producer.py'
    if args.clock_from_data:
        request['extractedClockEvidence']=request['extractedDataEvidence']
    if args.clock_from_data or any('extractedClockEvidence' in load(t) for t in current.get('coordinateTemplates',{}).values()):
        producer='m02_dff_clock_producer.py'
    if args.cell and 'extractedAssertionEvidence' in template:
        require(request.get('extractedPulseEvidence')==template['extractedAssertionEvidence'],
                'Upgraded data timing must preserve the verified assertion sweep')
        request['extractedAssertionEvidence']=template['extractedAssertionEvidence']
    if args.assertion_from_pulse:
        for key in ('extractedDataEvidence','extractedClockEvidence'):
            if key in template:
                request[key]=template[key]
        require('extractedPulseEvidence' in request,'Assertion requires an extracted pulse sweep')
        request['extractedAssertionEvidence']=request['extractedPulseEvidence']
    if args.assertion_from_pulse or any('extractedAssertionEvidence' in load(t) for t in current.get('coordinateTemplates',{}).values()):
        producer='m02_dff_assertion_producer.py'
    if any('extractedInputLoadEvidence' in load(t) for t in current.get('coordinateTemplates',{}).values()):
        producer='m02_dff_load_producer.py'
    if any('normalPower' in load(load(t)['extractedInputLoadEvidence']) for t in current.get('coordinateTemplates',{}).values() if 'extractedInputLoadEvidence' in load(t)):
        producer='m02_dff_power_producer.py'
    publish(request,catalog,entry,out,producer)


def prepare_publication(request, catalog, entry, out, producer):
    """Resume pre-submission work from an authenticated producer checkpoint under the caller's lock."""
    from m02_ibex_finish_from_floorplan import save as checkpoint
    source = out/'request.json'
    marker = out/'preparation.json'
    identity = dict(catalog=ref(catalog/'experimental-catalog.json'), recipe=ref(catalog/'recipe.json'),
                    producer=ref(TOOLS/producer), cell=entry['id'])
    if marker.is_file():
        state = read(marker)
        require(state['identity'] == identity and read(source) == request and state['request'] == ref(source),
                'Publication inputs differ from the existing preparation')
    else:
        require(not out.exists() or not any(out.iterdir()), 'Existing publication has no preparation checkpoint')
        out.mkdir(exist_ok=True)
        checkpoint(source, request)
        state = dict(identity=identity, request=ref(source))
        checkpoint(marker, state)
    product = out/'producer'
    if not product.exists():
        require('manifest' not in state,'Checkpointed producer output is missing')
        subprocess.run([sys.executable,str(TOOLS/producer),'--input',str(source),
                        '--output',str(product)],check=True)
    manifest_path = product/'manifest.json'
    manifest = read(manifest_path)
    require(manifest['inputRequest'] == state['request'] and manifest['producer'] == identity['producer']
            and all(manifest['outputs'][role] == ref(product/name)
                    for role,name in [('liberty','candidate.lib'),('result','result.json')]),
            'Stored producer outputs differ from the publication')
    if 'pathComparison' in manifest:
        for role, name in [('direct','direct.lib'),('independent','independent.lib'),('comparison','comparison.json')]:
            require(manifest['pathComparison'][role]['sha256'] == sha(product/'paired'/name),
                    'Stored paired publication artifact differs: '+role)
    if 'manifest' in state:
        require(state['manifest'] == ref(manifest_path),'Checkpointed producer manifest differs')
    else:
        state['manifest'] = ref(manifest_path)
        checkpoint(marker, state)
    target = out/'catalog'
    if 'catalogFiles' in state:
        require(state['catalogFiles'] == {f.name:ref(f) for f in target.iterdir() if f.is_file()},
                'Checkpointed catalog files differ')
    else:
        if target.exists():
            require(not (out/'workflow').exists(), 'Existing workflow uses an uncheckpointed catalog')
            archive = Path(tempfile.mkdtemp(prefix='interrupted-bind-',dir=out))
            target.rename(archive/'catalog')
        subprocess.run([sys.executable,str(TOOLS/'m02_bind_coordinate_templates.py'),str(catalog),str(target),str(out)],check=True)
        require((target/'recipe.json').is_file() and (target/'experimental-catalog.json').is_file(),
                'Incomplete publication catalog')
        state['catalogFiles'] = {f.name:ref(f) for f in target.iterdir() if f.is_file()}
        checkpoint(marker, state)


def publish(request,catalog,entry,out,producer):
    scale=request['sourceProvenance']['thresholdVariant']['scale']
    with out.with_name(out.name+'.publish.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        prepare_publication(request,catalog,entry,out,producer)
        workflow = out/'workflow'
        if not (workflow/'receipt.json').is_file():
            require(not workflow.exists(),'Existing workflow has no receipt. Inspect the submitted job before retrying.')
            env=dict(platform_env(),M02_CATALOG_DIR=str(out/'catalog'),M02_CELL=entry['id'],M02_CELL_VTH0_SCALE=scale,
                     M02_CELL_WORKFLOW_OUT=str(workflow),M02_KEEP_WORK='1')
            subprocess.run(['node','--import','tsx',str(TOOLS/'run-real-cell-workflow.mjs')],cwd=TOOLS.parents[1],env=env,check=True)
        finish_publication(out)


def finish_publication(out):
    require((out/'workflow/receipt.json').is_file(),'Missing published workflow receipt')
    with (out/'publication-check.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        proof=check(out,verify_existing=(out/'published-check.json').is_file())
        subprocess.run(['node','--import','tsx',str(TOOLS/'m02-check-published-library-item.mjs'),
                        str(out/'workflow/receipt.json'),str(out/'library-item.json'),str(out/'candidate-selection.json')],
                       cwd=TOOLS.parents[1],env=platform_env(),check=True)
    print(json.dumps(proof))


if __name__=='__main__':
    main()
