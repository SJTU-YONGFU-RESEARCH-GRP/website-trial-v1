"""Attach measured state leakage to copies of the two selected DFF event views and replay OpenSTA."""
import argparse
import fcntl
import math
from pathlib import Path
import re

from char_bridge import attribute, groups
from dff_producer_request import require
from m02_7t_dff_catalog import load, ref
from m02_dff_quiet_leakage_view import probe
from m02_ibex_finish_from_floorplan import checked, save
from m02_read_selected_dff_leakage import selected_tables
from m02_read_selected_dff_events import table_values
from m02_selected_dff_quiet import selected, measure
from m02_dff_quiet_leakage import bench, observed, quiet_states, state_id
from m02_verify_dff_quiet_leakage import integrated_power


def measured_rows(req, states, side):
    legal={state_id(s):s for s in quiet_states('rising_'+req['asyncControl']['kind']+'_dff',0)}
    require(len(legal)==12 and legal.keys()==states.keys(),'Twelve legal states required')
    rows={}
    for key,state in legal.items():
        row=states[key]
        record=row['captures'][side]
        folder=checked(record).parent
        require(row['state']==state and (folder/'bench.sp').read_text()==bench(req,state,side=='alternate'),
                'Different extracted stimulus or state')
        capture=observed(req,state,folder)
        watts=integrated_power(checked(capture['wave']),req['conditions']['vddV'])
        require(load(record)==dict(capture=capture,integratedWatts=watts) and row['watts'][side]==watts
                and abs(capture['watts']-watts)<=.001*capture['watts'],'Stored leakage differs from capture')
        rows[key]=(state,watts)
    return rows


def replay_clocked_states(request, proof_file):
    """Recheck retained leakage waveforms against a later publication of the same cell."""
    from m02_plan_dff_measurements import event_request_changed
    proof = load(ref(proof_file))
    identity = load(proof['inputs'])
    parent = load(identity['cell']['template'])
    event_request_changed(parent, request)
    web = load(identity['qualification'])
    release = load(web['releaseReadback'])
    master = request['master']
    published = load(identity['publication'])
    require(identity['cell']['master'] == master and web['candidate'] == identity['candidate']
            and release['cells'][master]['template'] == identity['cell']['template']
            and identity['baseLiberty'] == published['liberty']
            and load(published['characterization'])['request']['sha256'] == identity['cell']['template']['sha256'],
            'Clocked leakage source differs from the original selection')
    for binding in [request['gds'], request['extractedNetlist'], request['modelEntry'],
                    request['ngspice'], request['spinit'], *request['models']]:
        checked(binding)
    record = load(proof['measurements'])
    require(record['inputs'] == proof['inputs'], 'Different quiet-state acquisition')
    states = record['states']
    direct = measured_rows(request, states, 'direct')
    alternate = measured_rows(request, states, 'alternate')
    for name in direct:
        a, b = direct[name][1], alternate[name][1]
        require(abs(a-b) <= .05*max(a,b), 'Quiet-state preparations disagree')
    from tempfile import TemporaryDirectory
    from m02_dff_clock_width_view import probe as probe_clock

    base = checked(identity['baseLiberty']).read_text()
    widths = identity['cell']['publishedPs']
    require(set(widths)=={'low','high'} and set(proof['views'])=={'direct','alternate'},
            'Clocked archive lacks a view or a clock level')
    for side, rows in [('direct',direct), ('alternate',alternate)]:
        view = proof['views'][side]
        liberty = checked(view['liberty'])
        require(liberty.read_text()==render(parent,base,rows),
                'Archived Liberty differs from measured leakage or its published base')
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            watts = probe(liberty,parent,rows,folder)
            timing = {level:probe_clock(parent,liberty,level,value,folder) for level,value in widths.items()}
        require(watts==view['openstaWatts'] and timing==view['openstaClockPs'],
                'Archived OpenSTA leakage or clock widths differ from replay')
    return states


def reuse_clocked(candidate, archive, work):
    identity = selected(candidate)
    cells, sources = {}, {}
    for role, cell in identity['cells'].items():
        proof = archive/role/'verification.json'
        cells[role] = replay_clocked_states(load(cell['request']), proof)
        sources[role] = ref(proof)
    marker = work/'inputs.json'
    if marker.exists():
        require(load(ref(marker)) == identity, 'Different quiet-state destination')
    save(marker, identity)
    output = work/'quiet-states.json'
    result = dict(inputs=ref(marker), cells=cells, clockedSources=sources)
    if output.exists():
        require(load(ref(output)) == result, 'Different quiet-state result')
    save(output, result)


def acquire_or_replay(candidate, work):
    """Reuse a verified pair of local clocked archives when restoring a release."""
    marker = work/'inputs.json'
    completed = work/'quiet-states.json'
    if marker.exists():
        record = load(ref(completed)) if completed.exists() else {}
        if 'clockedSources' in record:
            archives = {checked(v).parent.parent for v in record['clockedSources'].values()}
            require(len(archives)==1, 'Quiet-state sources belong to different archives')
            reuse_clocked(candidate, archives.pop(), work)
        else:
            measure(candidate, work)
        return
    # Release restorations are nested beneath the source campaign. Only look
    # within its evidence tree and require both proofs from the same directory.
    from m02_plan_dff_measurements import ANNOTATIONS
    identity = selected(candidate)
    evidence = Path(__file__).resolve().parents[2]/'evidence'
    for parent in candidate.parents:
        if not parent.is_relative_to(evidence) or parent == evidence:
            break
        archive = parent/'quiet-states'
        for role, cell in identity['cells'].items():
            proof = archive/role/'verification.json'
            if not proof.is_file():
                break
            saved = load(load(load(ref(proof))['inputs'])['cell']['template'])
            current = load(cell['request'])
            if any(saved.get(k)!=current.get(k) for k in (saved.keys()|current.keys())-ANNOTATIONS):
                break
            if any(current.get(k)!=saved[k] for k in saved.keys() & (ANNOTATIONS-{'clockWidthEvidence','selectedAssertionEvidence'})):
                break
        else:
            reuse_clocked(candidate, archive, work)
            return
    measure(candidate, work)


def render(req,source,rows):
    master,=groups(source,'cell')
    require(master[0].strip('"')==req['master'] and attribute(source,'leakage_power_unit')=='1nW',
            'Different master or leakage power units')
    pins=req['pins']
    control='R' if req['asyncControl']['kind']=='reset' else 'S'
    blocks=[]
    conditions=set()
    for key,(state,watts) in sorted(rows.items()):
        condition=' & '.join(('' if state[bit] else '!')+pins[pin]
                             for bit,pin in [('Q','Q'),('D','D'),('C','CLK'),(control,'async')])
        conditions.add(condition)
        blocks.append(f'    leakage_power () {{\n      when : "{condition}";\n      value : {watts*1e9:.16g};\n    }}\n')
    existing = groups(source, 'leakage_power')
    count = len(existing)
    require(count in (4, 12), 'Expected four original or twelve clocked leakage states')
    if count == 12:
        require({attribute(body, 'when') for _, body in existing} == conditions,
                'Existing clocked leakage conditions differ from the measured states')
    pattern = r'(?m)(?:^    leakage_power\s*\(\)\s*\{[^{}]*\}[ \t]*\n){%d}' % count
    text, replacements = re.subn(pattern, lambda match: ''.join(blocks), source)
    require(replacements == 1, 'Expected one contiguous cell leakage table')
    power=max(watts for state,watts in rows.values())*1e9
    text,count=re.subn(r'(\bcell_leakage_power\s*:\s*)[^;]+;',lambda m:f'{m[1]}{power:.16g};',text)
    require(count==1,'Expected one default leakage')
    return text


def selected_library_view(identity, record, assembly, out, functions, *, event_power=False):
    """Replace leakage tables in the actual merged web library and replay the saved states."""
    from m02_archive_library_views import tokens
    from measured_characterization_v1 import check_library_context

    from m02_dff_input_load import readback
    from m02_read_dff_data_arcs import read_arcs
    qual=load(identity['qualification'])
    plan=load(qual['plan'])
    loads=load(qual['dffFullEventLoads'])
    timing=load(qual['dataReadback'])
    original=plan['branches']['treatment']['liberty']
    require(loads['liberty']==timing['liberty']==original,'Selected timing or load library differs')
    out.mkdir(parents=True,exist_ok=True)
    parent_lib=checked(original)
    event_binding=None
    if event_power:
        from m02_ibex_dff_power import derive
        powered=out/'measured-event-base.lib'
        masters={identity['cells'][kind]['master'] for kind in functions}
        matching=[c for c in assembly['selection']['cells'] if c['masterName'] in masters]
        require(len(matching)==len(masters),'Missing measured DFF')
        event_binding=derive(matching,parent_lib,powered,create=not powered.exists())
        require(event_binding and set(event_binding['cells'])==masters,'Missing event-power view')
        parent_lib=powered
    merged=parent_lib.read_text()
    cells=dict(groups(merged,'cell'))
    rows_by_master={}
    for kind in functions:
        source=identity['cells'][kind]
        req=load(source['request'])
        master=req['master']
        cell,=[c for c in assembly['selection']['cells'] if c['masterName']==master]
        binding=cell['evidence']['directLiberty'] if event_power else cell['liberty']
        parent=checked(binding).read_text()
        check_library_context(merged,parent)
        before=cells[master]
        require(tokens(before)==tokens(dict(groups(parent,'cell'))[master]) and merged.count(before)==1,
                'Web-selected DFF differs from the published source')
        rows=measured_rows(req,record['cells'][kind],'direct')
        updated=dict(groups(render(req,parent,rows),'cell'))[master]
        merged=merged.replace(before,updated,1)
        cells[master]=updated
        rows_by_master[master]=(req,rows,binding)
    require(dict(groups(merged,'cell'))==cells,'Unexpected change to merged cell inventory')
    target=out/'candidate.lib'
    if target.exists():
        require(target.read_text()==merged,'Stored merged library differs')
    else:
        target.write_text(merged)
    proofs={}
    for master,(req,rows,parent) in rows_by_master.items():
        selected_tables(req,target,{k:watts for k,(_,watts) in rows.items()})
        work=out/master
        work.mkdir(exist_ok=True)
        values=probe(target,req,rows,work)
        edges=read_arcs(req,target,work/'timing')
        expected=loads['cells'][master]
        require(expected['source']==req['fullEventLoadEvidence'],'Selected DFF load source differs')
        pins=load(expected['source'])['cells'][master]['views']['direct']['pins']
        actual=readback(target,master,pins)
        require(actual==expected['openstaPf'] and edges['picoseconds']==timing['cells'][master]['picoseconds'],
                'Updated leakage library changes timing or pin load')
        power=table_values(target.read_text(),req,paired=False)
        require(power==table_values(parent_lib.read_text(),req,paired=False),
                'Merged DFF event power differs from the web-selected library')
        power_checks=[]
        if event_power:
            from m02_dff_full_power_view import extend, control_power
            from m02_dff_normal_power_view import probe as probe_power
            full=load(req['fullEventLoadEvidence'])['cells'][master]
            entry,=[c for c in assembly['selection']['cells'] if c['masterName']==master]
            _,normal,allocation,_=extend(checked(entry['liberty']).read_text(),req,full,'direct')
            power_dir=work/'power'
            power_dir.mkdir(exist_ok=True)
            tests=probe_power(target,req,normal,allocation,power_dir)+control_power(target,req,full,'direct',power_dir)
            power_checks=[{k:v for k,v in test.items() if k!='log'} for test in tests]
            require(power_checks==event_binding['cells'][master]['opensta'],'Integrated event-power check differs')
        proofs[master]=dict(parent=parent,retainedPowerEntries=len(power),powerChecks=power_checks,openstaWatts=values,log=ref(work/'opensta.log'),
                            dataTiming=edges,inputLoadPf=actual)
    return dict(parent=original,derived=ref(target),cells=proofs,eventPower=event_binding)


def build(candidate,measurement,out):
    identity=selected(candidate)
    record=load(ref(measurement))
    require(load(record['inputs'])==identity and set(record['cells'])==set(identity['cells']),
            'Different candidate or missing DFF')
    qual=load(identity['qualification'])
    assembly=load(load(qual['library'])['preparation']['assembly']['manifest'])
    proof={}
    for kind,source in identity['cells'].items():
        req=load(source['request'])
        cell,=[c for c in assembly['selection']['cells'] if c['masterName']==source['master']]
        comparison=load(source['comparison'])
        results={}
        for side,stimulus,role in [('direct','direct','directLiberty'),('independent','alternate','independentLiberty')]:
            original=cell['evidence'][role]
            require(original['sha256']==comparison['views'][side]['sha256'],'Selected power view differs')
            rows=measured_rows(req,record['cells'][kind],stimulus)
            folder=out/kind/side
            folder.mkdir(exist_ok=True,parents=True)
            target=folder/'candidate.lib'
            text=render(req,checked(original).read_text(),rows)
            if target.exists():
                require(target.read_text()==text,'Stored view differs')
            else:
                target.write_text(text)
            power=table_values(text,req,paired=False)
            require(power and power==table_values(checked(original).read_text(),req,paired=False),
                    'New leakage changes measured event power')
            selected_tables(req,target,{k:w for k,(s,w) in rows.items()})
            values=probe(target,req,rows,folder)
            results[side]=dict(original=original,liberty=ref(target),retainedPowerEntries=len(power),openstaWatts=values,log=ref(folder/'opensta.log'))
        for key in results['direct']['openstaWatts']:
            a,b=(results[s]['openstaWatts'][key] for s in ('direct','independent'))
            require(abs(a-b)<=.05*max(a,b),'Selected quiet-state preparations disagree')
        proof[kind]=results
    merged=selected_library_view(identity,record,assembly,out/'merged',identity['cells'])
    backend=selected_library_view(identity,record,assembly,out/'ibex',identity['cells'],event_power=True)
    save(out/'views.json',dict(candidate=identity['candidate'],measurement=ref(measurement),cells=proof,
                               merged=merged,ibex=backend))


def check_published_quiet(folder, request):
    from m02_7t_dff_catalog import read
    from m02_web_candidate_from_release import selected_quiet_readback
    publication = read(folder/'published-check.json')
    cell, = read(folder/'candidate-selection.json')['cells']
    require(cell['masterName'] == request['master'] and cell['liberty'] == publication['liberty'],
            'Selected unit does not match the published leakage library')
    return selected_quiet_readback(cell, request, load(cell['evidence']['pathComparison']),
                                   checked(publication['liberty']), folder)


def event_table_coverage(text, request, ledger):
    tables = table_values(text,request,paired=False)
    missing, differing = [], []
    for event, row in ledger.items():
        key = row['table']
        if key not in tables:
            missing.append(event)
        elif tables[key] != row['joules']:
            differing.append(event)
    return dict(matched=len(ledger)-len(missing)-len(differing),
                missing=sorted(missing),differentValues=sorted(differing))


def compare_selected_backend_power(web, inputs, folder=None):
    from m02_dff_full_power_view import extend
    from m02_archive_library_views import tokens
    from measured_characterization_v1 import check_library_context
    from support_role_resolver import lib_groups
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    selected = load(web['plan'])['branches']['treatment']['liberty']
    effective = inputs['views']['liberty']
    power = inputs['dffEventPower']
    require(inputs['receipt']==web['library'] and power['output']==effective and
            all(inputs['resolved'][k]==[effective['path']] for k in
                ('LIB_FILES','BC_LIB_FILES','TC_LIB_FILES','WC_LIB_FILES')),
            'Different selection or effective Ibex input')
    source_text, effective_text = (checked(f).read_text() for f in (selected,effective))
    selected_cells = lib_groups(source_text,'cell')
    cells = {}
    for cell in assembly['selection']['cells']:
        master = cell['masterName']
        if master not in power['cells']:
            continue
        row = power['cells'][master]
        report = load(cell['evidence']['characterization'])
        request = load(report['request'])
        comparison = load(row['comparison'])
        require(row['workflow']==cell['workflowId'] and row['base']==cell['liberty']
                and row['comparison']==cell['evidence']['pathComparison']
                and row['direct']==cell['evidence']['directLiberty']
                and comparison['selectedLibertySha256']==row['base']['sha256']
                and comparison['requestSha256']==report['request']['sha256']
                and comparison['loadEvidenceSha256']==request['fullEventLoadEvidence']['sha256'],
                'Power coverage belongs to another selected DFF')
        original = checked(cell['liberty']).read_text()
        check_library_context(source_text,original)
        check_library_context(effective_text,original)
        require(tokens(selected_cells[master])==tokens(lib_groups(original,'cell')[master]),
                'Web event coverage differs from the selected workflow')
        measured = load(request['fullEventLoadEvidence'])['cells'][master]
        # Use a single-cell source: extend() rebuilds its internal_power groups.
        direct = checked(row['direct']).read_text()
        _,normal,allocation,ledger = extend(direct,request,measured,'direct')
        require(len(ledger)==36 and {k:v['joules'] for k,v in ledger.items()}==comparison['pathRecords']['direct'],
                'Incomplete or different measured event domain')
        actual = event_table_coverage(effective_text,request,ledger)
        require(actual['matched']==36 and table_values(effective_text,request,paired=False)==
                table_values(direct,request,paired=False),'Final Ibex power entries differ from the direct measurement')
        cells[master] = dict(workflow=cell['workflowId'],measurement=report['request'],
                             comparison=row['comparison'],selected=event_table_coverage(source_text,request,ledger),
                             effective=actual)
        marker = report['measurement'].get('selectedEventPower')
        if marker is not None:
            require(marker == dict(source=request['fullEventLoadEvidence'], events=36, path='direct')
                    and cells[master]['selected']['matched'] == 36
                    and table_values(source_text,request,paired=False) == table_values(direct,request,paired=False),
                    'Promoted Web power tables differ from the original event inventory')
            if folder is not None:
                from m02_dff_normal_power_view import probe
                from m02_dff_full_power_view import control_power
                work = folder/'selected-power-sta'/master
                work.mkdir(parents=True, exist_ok=True)
                library = checked(selected)
                samples = probe(library,request,normal,allocation,work)
                samples += control_power(library,request,measured,'direct',work)
                readings = [{key:value for key,value in sample.items() if key!='log'} for sample in samples]
                require(len(samples) == 10 and readings == row['opensta'],
                        'Web and Ibex OpenSTA power measurements differ')
                cells[master]['selectedOpensta'] = samples
    require(cells.keys()==power['cells'].keys() and len(cells)==2,'Expected both selected DFFs')
    return dict(candidate=web['candidate'],coordinate=web['coordinate'],selected=selected,
                effective=effective,cells=cells)


def verify_joint_backend(backend, delivery, expected, folder):
    web = load(delivery['qualification'])
    inputs = load(backend['inputs'])
    power = inputs.get('dffEventPower', {})
    require(backend['candidate'] == delivery['candidate'] == web['candidate']
            and backend['qualification'] == delivery['qualification']
            and backend['quietStates'] == expected,
            'Effective Ibex input lacks the two published twelve-state leakage tables')
    require(inputs['views']['liberty'] == backend['liberty'] == power.get('output')
            and set(power.get('cells', {})) == set(expected),
            'Joint leakage release lost the effective event-power library')
    checked(backend['liberty'])
    leakage_file = checked(backend['inputs']).parent/'final-dff-leakage'/'verification.json'
    leakage = load(ref(leakage_file))
    require(leakage['candidate'] == backend['candidate'] and leakage['liberty'] == backend['liberty']
            and set(leakage['cells']) == set(expected) and inputs['receipt'] == web['library'],
            'Measured leakage belongs to a different effective library')
    cells = {}
    for master in expected:
        row = power['cells'][master]
        quiet = load(web['dffSelectedQuiet'][master])
        observed = leakage['cells'][master]
        checked(observed['log'])
        readings=observed['openstaWatts']
        measured=quiet['watts']['direct']
        require(readings.keys()==measured.keys() and all(
                math.isclose(value,measured[state],rel_tol=2e-6,abs_tol=1e-18)
                for state,value in readings.items()), 'Effective leakage differs from web measurements: '+master)
        require(observed['source'] == web['dffSelectedQuiet'][master]
                and len(observed['openstaWatts']) == expected[master]
                and row['workflow'] == quiet['workflow'] and row['comparison'] == quiet['comparison']
                and row['events'] == 36 and len(row['opensta']) == 10,
                'Final dynamic and static power do not cover the same selected DFF')
        cells[master] = dict(workflow=row['workflow'], comparison=row['comparison'],
                             leakageStates=expected[master], events=row['events'], powerChecks=len(row['opensta']))
    coverage = compare_selected_backend_power(web, inputs, folder)
    save(folder/'selected-backend-event-coverage.json',coverage)
    save(folder/'joint-dff-power.json', dict(candidate=backend['candidate'], qualification=backend['qualification'],
         inputs=backend['inputs'], liberty=backend['liberty'], leakage=ref(leakage_file), cells=cells))


def parent_clock_pair(candidate):
    """Carry a registered pair across a leakage-only revision of its two DFFs."""
    event_file = candidate.parent/'ibex-event-power.json'
    if not event_file.is_file():
        return None
    previous = load(ref(event_file))
    if previous['delivery'] != ref(candidate/'delivery.json'):
        return None
    inputs = checked(previous['inputs'])
    marker = inputs.parent/'clock-pair-replay.json'
    if not marker.is_file():
        return None
    receipt = load(ref(marker))
    pair = load(receipt['pair'])
    require(receipt['delivery'] == previous['delivery'] == pair['delivery']
            and load(receipt['widths'])['inputs'] == previous['inputs']
            and pair['replayedFrom'] == receipt['source'],
            'Archived clock pair differs from the parent Ibex input')
    return checked(receipt['source'])


def publish_pair(candidate, measurement, output, fixtures):
    from m02_candidate_clock_widths import prepare_ibex
    from m02_advance_dff_candidate import advance
    from m02_publish_dff_release import publish
    from m02_7t_dff_catalog import read
    identity = selected(candidate)
    views = read(output/'views.json')
    require(views['candidate'] == identity['candidate'] and views['measurement'] == ref(measurement),
            'Leakage views belong to a different candidate or acquisition')
    inputs = load(read(candidate/'delivery.json')['inputs'])
    catalog = checked(inputs['catalog']).parent
    entries = read(catalog/'experimental-catalog.json')['cells']
    publications = {}
    for role, source in identity['cells'].items():
        request = load(source['request'])
        entry, = [e for e in entries if e['function'] == role and e['master'] == request['master']]
        scale = request['sourceProvenance']['thresholdVariant']['scale']
        require(load(entry['config'])['charRuntime']['coordinateTemplates'][scale] == source['request']
                and 'selectedQuietEvidence' not in request, 'Different source template for quiet-state release')
        request['selectedQuietEvidence'] = ref(measurement)
        folder = output/('publication-'+role.lower())
        publish(request,catalog,entry,folder,'m02_dff_selected_quiet_producer.py')
        check_published_quiet(folder, request)
        publications[role] = folder
    release = output/'candidate'
    delivery = advance(candidate, publications['DFF_RESET'], release, fixtures, second=publications['DFF_SET'])
    require(checked(delivery).parent == release.resolve(), 'Unexpected joint release directory')
    prepared = prepare_ibex(release, release/'ibex-preparation',parent_clock_pair(candidate))
    backend = load(prepared)
    expected = {cell['master']: 12 for cell in identity['cells'].values()}
    verify_joint_backend(backend, load(delivery), expected, checked(prepared).parent)
    return delivery


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('candidate','measurement','output'):
        p.add_argument(name,type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--reuse-clocked',type=Path,help='Replay the two clocked DFF leakage archives against the selected candidate')
    mode.add_argument('--acquire',action='store_true',help='Acquire missing measurements before building views')
    p.add_argument('--publish',type=Path,metavar='FIXTURES',help='Publish both checked DFFs and advance the eight-cell web candidate and verify its effective Ibex input')
    args=p.parse_args()
    if args.acquire or args.reuse_clocked:
        if args.measurement.name!='quiet-states.json':
            p.error('Measurement output must end in quiet-states.json')
        work=args.measurement.resolve().parent
        work.mkdir(parents=True,exist_ok=True)
        with (work/'candidate.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if args.reuse_clocked:
                reuse_clocked(args.candidate.resolve(),args.reuse_clocked.resolve(),work)
            else:
                acquire_or_replay(args.candidate.resolve(),work)
    out=args.output.resolve()
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.with_name(out.name+'.views.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        build(args.candidate.resolve(),args.measurement.resolve(),out)
        if args.publish:
            publish_pair(args.candidate.resolve(),args.measurement.resolve(),out,args.publish.resolve())
