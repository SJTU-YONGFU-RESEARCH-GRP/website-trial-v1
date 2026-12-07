"""Replay selected async-to-Q timing against both published power-event waveforms."""
import argparse
from pathlib import Path

from dff_producer import crossings, require
from m02_7t_dff_catalog import load, read, ref
from m02_async_output_arc import add_arc, measure, sta_assertion
from m02_dff_event_windows import archive_windows
from m02_ibex_finish_from_floorplan import checked, save
from m02_plan_dff_measurements import event_request_changed, check_selected_event_decks
from sequential_latch_capacitance_v1 import trace, window


def measure_side(binding, side, control, entry):
    names, rows = trace(binding)
    start, end = entry['plan']['energyInterval']
    samples = window(rows, start, end, 5.00001e-12)
    output, pin = ('q', 'nctrl') if side == 'independent' else ('sd_q', 'sd_'+control.lower())
    vdd = entry['condition']['vddV']
    rising = control == 'S'

    def edge(node, fraction, up):
        column = names.index('v('+node+')')
        t, = crossings(samples, column, vdd*fraction, up)
        require(not crossings(samples, column, vdd*fraction, not up), 'Ambiguous assertion transition')
        return t

    stimulus = edge(pin, .5, False)
    first, middle, last = [edge(output, value, rising) for value in ((.2,.5,.8) if rising else (.8,.5,.2))]
    require(stimulus < first < middle < last, 'Asynchronous output did not follow the control')
    return dict(delayPs=(middle-stimulus)*1e12, slewPs=(last-first)*1e12)


def compare(qualification, output, plan=None, kind=None, supplemental=None):
    web = read(qualification)
    chain = load(web['chain'])
    require(chain['view']['data']['id']==web['candidate'] and chain['coordinate']==web['coordinate'],
            'Wrong web candidate')
    selected = load(web['releaseReadback'])
    liberty = checked(load(web['plan'])['branches']['treatment']['liberty'])
    require(selected['coordinate']==web['coordinate'] and ref(liberty)==selected['liberty'], 'Wrong selected Liberty')
    cells = {}
    if plan:
        source=read(plan)
        prior=load(source['qualification'])
        require(source['coordinate']==prior['coordinate']==web['coordinate'] and
                source['candidate']==prior['candidate'], 'Acquisition coordinate differs')
    for master,row in selected['cells'].items():
        req = load(row['template'])
        if kind and req['asyncControl']['kind']!=kind:
            continue
        require(master==req['master'],'Wrong selected master')
        reset = req['asyncControl']['kind']=='reset'
        control = 'R' if reset else 'S'
        initial = int(reset)
        eid = f'C0,D{initial},Q{initial},{control}1/{control}_fall'
        view_changed = False
        event_source = source if plan else None
        if event_source is None and 'selectedAssertionEvidence' in req:
            prior_assertion = load(req['selectedAssertionEvidence'])
            event_source = load(prior_assertion['acquisition'])
            require(event_source['coordinate'] == web['coordinate'] and
                    prior_assertion['cells'][master]['event'] == eid,
                    'Selected assertion acquisition or event differs')
        if event_source is not None:
            require(master in event_source['cells'],'Missing DFF in supplied acquisition')
            inventory=event_source['cells'][master]
            view_changed = event_request_changed(load(inventory['template']),req)
            evidence=inventory['replayed'][eid]['eventEnergy']
        else:
            full = load(req['fullEventLoadEvidence'])
            source = load(full['plan'])
            require(web['coordinate']==full['coordinate']==source['coordinate'],'Wrong power measurement coordinate')
            evidence = full['cells'][master]['events'][eid]['sources']['eventEnergy']
            require(evidence==source['cells'][master]['replayed'][eid]['eventEnergy'], 'Event acquisition differs')
        stored = load(evidence)
        physical = checked(stored['request'])
        physical_changed = event_request_changed(read(physical),req)
        comparison = checked(stored['source'])
        require(archive_windows(physical,comparison.parent)==evidence, 'Assertion event replay differs')
        pair = read(comparison)
        if view_changed or physical_changed:
            check_selected_event_decks(checked(row['template']),pair)
        entry = load(pair['entry'])
        require(entry['event']==pair['event'] and entry['event']['id']==eid and entry['event']['outputToggle'],
                'Unexpected asynchronous control or Q state')
        report = load(row['characterization'])
        require(report['request']==row['template'] or load(report['request'])==req, 'Selected timing source differs')
        key = 'wideAssertion' if 'wideAssertionEvidence' in req else 'extractedAssertion'
        if 'selectedAssertionEvidence' in req:
            key='selectedAssertion'
        fixture=output.parent/'assertion-sta'/master
        covered=key in report['measurement']
        probe_lib=liberty
        if covered:
            measured=report['measurement'][key]
        else:
            if supplemental:
                from m02_dff_wide_assertion_producer import measurement
                measured=measurement(dict(req,wideAssertionEvidence=ref(supplemental)))
            else:
                measured=measure(req)
            fixture.mkdir(parents=True,exist_ok=True)
            probe_lib=fixture/'with-assertion.lib'
            probe_lib.write_text(add_arc(req,liberty,measured))
        sta = sta_assertion(req,probe_lib,measured,fixture)
        observed = {}
        for side,result in pair['results'].items():
            values = measure_side(result['waveform'],side,control,entry)
            errors = {k:abs(v-sta[k])/abs(sta[k]) for k,v in values.items()}
            observed[side] = dict(**values,relativeDifference=errors,waveform=result['waveform'])
        cells[master] = dict(event=eid,template=row['template'],evidence=evidence,opensta=sta,paths=observed,
                             withinFivePercent=all(max(v['relativeDifference'].values())<=.05 for v in observed.values()))
        if not covered:
            cells[master].update(selectedArcMissing=True,probedLiberty=ref(probe_lib),
                                 pulseEvidence=req['extractedPulseEvidence'])
            if supplemental:
                cells[master]['supplemental']=ref(supplemental)
    require(len(cells)==(1 if kind else 2),'Expected selected DFF coverage')
    summary = dict(candidate=web['candidate'],qualification=ref(qualification),liberty=ref(liberty),cells=cells,
                   withinFivePercent=all(row['withinFivePercent'] for row in cells.values()))
    if plan:
        summary.update(acquisition=ref(plan),selectedKind=kind)
    save(output,summary)
    return summary


def measured_roles(cells):
    roles = []
    for row in cells.values():
        request = load(row['template'])
        if ('selectedAssertionEvidence' in request or
                ('fullEventLoadEvidence' in request and
                 ('assertionReadback' in row or 'wideAssertionReadback' in row))):
            roles.append(request['asyncControl']['kind'])
    return roles


def confirm_backend(qualification, inputs_path):
    web = read(qualification)
    selected = load(web['releaseReadback'])
    roles = measured_roles(selected['cells'])
    if not roles:
        return
    inputs = read(inputs_path)
    backend = load(inputs['releaseCheck'])
    liberty = checked(inputs['views']['liberty'])
    require(web['library'] == inputs['receipt'] and web['coordinate'] == inputs['coordinate']
            and all(inputs['resolved'][key] == [str(liberty)] for key in
                    ('LIB_FILES', 'BC_LIB_FILES', 'WC_LIB_FILES', 'TC_LIB_FILES')),
            'Final assertion readback selected a different Ibex library')
    folder = inputs_path.parent/'independent-assertion-readback'
    folder.mkdir(exist_ok=True)
    kind = None if set(roles) == {'reset','set'} else roles[0]
    comparison = folder/'waveform-comparison.json'
    waveforms = compare(qualification, comparison, kind=kind)
    cells = {}
    for master, row in waveforms['cells'].items():
        source = selected['cells'][master]
        final = backend['cells'][master]
        require(row['withinFivePercent'] and not row.get('selectedArcMissing')
                and source['template'] == final['template'] == row['template']
                and source['characterization']['sha256'] == final['characterization']['sha256'],
                'Final assertion cell differs from independently checked web selection')
        request = load(final['template'])
        key = ('selectedAssertion' if 'selectedAssertionEvidence' in request else
               'wideAssertion' if 'wideAssertionEvidence' in request else 'extractedAssertion')
        measured = load(final['characterization'])['measurement'][key]
        observed = sta_assertion(request, liberty, measured, folder/master)
        require(all(observed[k] == row['opensta'][k] for k in ('delayPs','slewPs')),
                'Backend asynchronous output timing differs from web selection')
        cells[master] = observed
    return save(folder/'verification.json', dict(candidate=web['candidate'], coordinate=web['coordinate'],
                inputs=ref(inputs_path), liberty=ref(liberty), waveforms=ref(comparison), cells=cells))


def measured_release(req):
    from m02_dff_release_constraints import constraints
    sources = req['releaseEvidence']
    require(set(sources)=={'direct','libcharx'},'Expected paired release measurements')
    base = load(load(sources['direct'])['request'])
    require(all(req.get(k)==v for k,v in base.items()),'Different selected physical release request')
    return constraints(dict(base,releaseEvidence=sources))


def read_release_table(req, text, result):
    import math
    import re
    from char_bridge import attribute, groups
    from support_role_resolver import lib_groups
    master = req['master']
    require(attribute(text.split('cell (',1)[0],'time_unit')=='1ns','Expected nanosecond timing units')
    pin = lib_groups(lib_groups(text,'cell')[master],'pin')[req['pins']['async']]
    observed = {}
    for args,arc in groups(pin,'timing'):
        timing = attribute(arc,'timing_type')
        if timing not in ('recovery_rising','removal_rising'):
            continue
        key = timing.split('_')[0]
        require(not args and key not in observed and attribute(arc,'related_pin')==req['pins']['CLK'],
                'Duplicate or incorrect release clock')
        (axis,table), = groups(arc,'rise_constraint')
        require(axis=='scalar','Expected scalar release constraint')
        value, = re.findall(r'values\s*\(\s*"([^"]+)"\s*\)\s*;',table)
        observed[key] = float(value)*1e-9
    require(set(observed)==set(result['passSeconds']) and all(
        math.isclose(observed[k],v,rel_tol=1e-12,abs_tol=1e-24) for k,v in result['passSeconds'].items()),
        'Selected release constraints differ from measured boundaries')
    return observed


def release_constraints(qualification, output, kind=None, backend_inputs=None):
    import math
    web = read(qualification)
    release = load(web['releaseReadback'])
    library = load(web['plan'])['branches']['treatment']['liberty']
    require(release['liberty']==library and release['coordinate']==web['coordinate'],
            'Release constraint library differs from selected plan')
    text = checked(library).read_text()
    backend = {}
    if backend_inputs:
        inputs = read(backend_inputs)
        final = checked(inputs['views']['liberty'])
        merged = load(inputs['releaseCheck'])
        require(inputs['receipt']==web['library'] and inputs['coordinate']==merged['coordinate']==web['coordinate']
                and all(inputs['resolved'][key]==[str(final)] for key in
                        ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
                'Ibex release constraints use a different library or coordinate')
        backend = dict(inputs=ref(backend_inputs),liberty=ref(final),cells={})
    cells = {}
    for master,row in release['cells'].items():
        req = load(row['template'])
        if kind and req['asyncControl']['kind']!=kind:
            continue
        require(req['master']==master,'Different selected release master')
        result = measured_release(req)
        table = result
        if 'releaseStateEvidence' in req:
            from m02_selected_dff_energy_tables import native_release_state
            stored = load(row['characterization'])['measurement']
            state = native_release_state(req,stored)
            require(web['dffReleaseStateReplay'][master]['source']==req['releaseStateEvidence']
                    and row['releaseState']==stored['releaseState'],'Selected web release evidence differs')
            values = {k:max(path[k][1] for path in state['intervals'].values())/1e12 for k in state['kinds']}
            table = dict(passSeconds=dict(result['passSeconds'],**values))
        observed = read_release_table(req,text,table)
        cells[master] = dict(template=row['template'],selectedSeconds=observed,measurement=result)
        if 'releaseStateEvidence' in req:
            cells[master]['releaseState'] = dict(source=req['releaseStateEvidence'],**state)
        if backend_inputs:
            from m02_ibex_synthesis_from_export import final_async_timing
            final_row = merged['cells'][master]
            require(final_row['template']==row['template'] and
                    final_row['characterization']['sha256']==row['characterization']['sha256'],
                    'Ibex release constraint source differs from web selection')
            work = output.parent/(output.stem+'-sta')/master
            measured = final_async_timing(req,final_row,final,work)
            require(all(math.isclose(measured['seconds'][k],v,rel_tol=1e-12,abs_tol=1e-24)
                        for k,v in observed.items()), 'Ibex release constraint differs from selected boundary')
            backend['cells'][master] = dict(seconds=measured['seconds'],log=measured['log'])
    require(len(cells)==(1 if kind else 2),'Missing selected DFF release constraints')
    return save(output,dict(qualification=ref(qualification),candidate=web['candidate'],liberty=library,cells=cells,**(dict(backend=backend) if backend else {})))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--plan',type=Path,help='Revalidate a frozen event plan for the same operating coordinate')
    parser.add_argument('--kind',choices=('reset','set'),help='Verify one selected DFF')
    parser.add_argument('--supplemental',type=Path,help='Verified wide assertion report for a selected cell')
    parser.add_argument('--release-constraints',action='store_true',help='Replay recovery and removal bounds against the selected Liberty')
    parser.add_argument('--ibex-inputs',type=Path,help='Check release constraints in the resolved Ibex library using OpenSTA')
    args=parser.parse_args()
    if args.ibex_inputs and not args.release_constraints:
        parser.error('--ibex-inputs requires --release-constraints')
    if args.release_constraints:
        if args.plan or args.supplemental:
            parser.error('Release constraints use the selected measurement request')
        release_constraints(args.qualification.resolve(),args.output.resolve(),args.kind,args.ibex_inputs.resolve() if args.ibex_inputs else None)
        raise SystemExit(0)
    if args.supplemental and not args.kind:
        parser.error('--supplemental requires one selected kind')
    raise SystemExit(0 if compare(args.qualification.resolve(),args.output.resolve(),args.plan.resolve() if args.plan else None,args.kind,args.supplemental.resolve() if args.supplemental else None)['withinFivePercent'] else 1)
