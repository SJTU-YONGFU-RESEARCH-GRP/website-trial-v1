"""Submit a measured 7T or 9T release through the isolated Web candidate and qualification routes."""
import argparse
from pathlib import Path
import subprocess

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_official_support_lef import build as official_support
from m02_release_measured_libraries import run
from m02_platform_environment import platform_env


def confirm_qualification_views(verification, submitted_plan):
    native = read(verification)
    bound = verification.parent/'plans'/('qualification-'+native['planSha256']+'.json')
    plan = load(dict(path=str(bound),sha256=native['planSha256']))
    submitted = read(submitted_plan)
    for branch in ('reference','treatment'):
        for key in ('lef','liberty'):
            original = checked(submitted['branches'][branch][key])
            actual = checked(plan['branches'][branch][key])
            if original!=actual and ref(original)['sha256']!=ref(actual)['sha256']:
                raise ValueError('Qualification used a different '+branch+' '+key)


def qualified_dff_record(selected, cell, verification):
    records = [row for row in verification.get('verifiedDffEventTables',[]) if row['master']==cell['masterName']]
    if len(records)!=1:
        raise ValueError('Missing or duplicate platform pulse replay for '+cell['masterName'])
    record, = records
    # The web service copies the registered workflow under its isolated storage root.
    # Verify both copies and the originating job-relative path.
    original = checked(cell['evidence']['pathComparison'])
    staged = checked(record['comparison'])
    suffix = '/storage/results/'
    original_path = str(original).rpartition(suffix)
    staged_path = str(staged).rpartition(suffix)
    comparison_matches = (original == staged or (original_path[1] and original_path[2] == staged_path[2]
                          and staged_path[1] and record['comparison']['sha256'] == cell['evidence']['pathComparison']['sha256']))
    if (record['selectedLiberty']!=selected or record['workflow']!=cell['workflowId']
            or not comparison_matches):
        raise ValueError('Platform replay belongs to another DFF workflow')
    return record


def check_qualified_pulse(request, selected, cell, verification, bounds):
    record = qualified_dff_record(selected,cell,verification)
    pulse = record.get('asyncLowPulse',{})
    proof = load(request['asyncStateEvidence'])
    acquisition, = load(proof['pulseMeasurement'])['cells']
    bracket = acquisition['stateBracket']
    if (pulse.get('control')!=request['asyncControl'] or pulse.get('stateEvidence')!=request['asyncStateEvidence']
            or bracket['status']!='verified' or pulse.get('repeatedEndpointRuns')!=bracket['distinctRuns']
            or any(pulse.get(k)!=bounds[k] or bounds[k]!=bracket[k] for k in ('failPs','passPs'))
            or pulse.get('observationWindow',{}).get('tooShort')!=[]):
        raise ValueError('Platform pulse replay differs from the selected state measurement for '+cell['masterName'])
    return dict(workflow=record['workflow'],repeatedEndpointRuns=bracket['distinctRuns'])


def check_qualified_clocks(request, selected, cell, verification, widths):
    record = qualified_dff_record(selected,cell,verification)
    replays = {}
    if widths.get('stateEvidence',{})!=request['clockStateEvidence']:
        raise ValueError('Platform clock sources differ from selected publication')
    for level,binding in request['clockStateEvidence'].items():
        proof = load(binding)
        measurement = load(proof['measurement'])
        bracket = measurement['bracket']
        qualified = record['clockPulseWidths'][level]
        expected = [bracket['failPs'],bracket['passPs']]
        if (measurement['level']!=level or bracket['status']!='verified' or qualified['source']!=binding
                or load(measurement['request'])!={k:v for k,v in request.items() if k!='clockStateEvidence'}
                or qualified['failPassPs']!=expected or widths['openstaPs'][level]!=expected[1]
                or qualified['repeats']*4!=bracket['distinctRuns']
                or qualified['observationWindow'].get('metric')!='pulse_C_'+level
                or qualified['observationWindow'].get('tooShort')!=[]):
            raise ValueError('Published clock boundary differs from the platform replay for '+cell['masterName'])
        replays[level] = dict(source=binding,failPassPs=expected,repeatedEndpointRuns=bracket['distinctRuns'])
    return dict(workflow=cell['workflowId'],levels=replays)



def check_qualified_release(request, selected, cell, verification, archived):
    from math import isclose
    from m02_release_state_binding import resolve
    measurement = load(cell['evidence']['characterization'])['measurement']
    _,state = resolve(request,measurement)
    record = qualified_dff_record(selected,cell,verification)['asyncRelease']
    if archived.get('releaseState')!=state or record.get('stateEvidence')!=state['source']:
        raise ValueError('Platform release-state source differs')
    proof = load(state['source'])
    counts = {}
    for kind,binding in proof['measurements'].items():
        paths = load(binding)['paths']
        counts[kind] = sum(len(path['bracket'][key]) for path in paths.values() for key in ('failTrials','passTrials'))
        for engine,side in [('direct','direct'),('libcharx','independent')]:
            bracket = paths[side]['bracket']
            bounds = [round(bracket[k+'CoordinateSeconds']*1e12) for k in ('fail','pass')]
            if bounds!=record['intervalsPs'][engine][kind]:
                raise ValueError('Platform release endpoints differ from measured state')
        value = state['passSeconds'][kind]
        if record['passingPs'][kind]!=round(value*1e12) or not isclose(archived['seconds'][kind],value,abs_tol=5e-16,rel_tol=0):
            raise ValueError('Platform release time differs from the archived Liberty')
    if 'stateRuns' in record and record['stateRuns']!=counts:
        raise ValueError('Platform release repetition counts differ from measured endpoints')
    return dict(workflow=cell['workflowId'],**state)


def parent_characterization(request):
    """Resolve the original power and clock measurements for a state-data timing update."""
    from m02_clock_state_binding import parent_request
    from m02_release_state_binding import resolve
    request,_ = resolve(request)
    request = parent_request(request)
    if 'stateDataEvidence' not in request:
        return request
    from m02_7t_dff_catalog import load
    parent = load(load(request['stateDataEvidence'])['request'])
    if 'asyncStateEvidence' in request:
        pulse = load(request['asyncStateEvidence'])
        if (pulse['stateData'] != request['stateDataEvidence'] or load(pulse['request']) != parent
                or pulse['master'] != request['master']):
            raise ValueError('Async state update belongs to another parent')
        request = {k:v for k,v in request.items() if k != 'asyncStateEvidence'}
    if request != dict(parent,stateDataEvidence=request['stateDataEvidence']):
        raise ValueError('State-data update differs from the measured parent cell')
    return parent


def paired_energy_readback(request, sources, comparison):
    """Regenerate each expected event table from the selected measurements and compare the three libraries."""
    from m02_7t_dff_catalog import load
    from m02_dff_full_power_view import extend
    from m02_read_selected_dff_events import table_values

    proof = load(request['fullEventLoadEvidence'])['cells'][request['master']]
    base = checked(proof['baseLiberty']).read_text()
    tables = {name: table_values(checked(binding).read_text(),request,paired=False)
              for name,binding in sources.items()}
    ledger = {}
    for side in ('direct','independent'):
        rendered, _, _, ledger[side] = extend(base,request,proof,side)
        expected = table_values(rendered,request,paired=False)
        if tables[side] != expected or (side=='direct' and tables['selected'] != expected):
            raise ValueError('Published DFF energy tables differ from measured events: '+side)
    differences = {}
    for event,left in ledger['direct'].items():
        right = ledger['independent'][event]
        if left['table'] != right['table']:
            raise ValueError('DFF energy table owner differs across paths')
        a,b = left['joules'],right['joules']
        differences[event] = abs(a-b)/max(abs(a),abs(b),1e-30)
    if differences != comparison['relativeDifferences'] or max(differences.values()) > .05:
        raise ValueError('Published DFF energy differences disagree with measured events')
    return dict(events=len(differences),maximumRelativeDifference=max(differences.values()),
                source=request['fullEventLoadEvidence'])


def selected_dff_tables(selected, cell, comparison):
    """Read pin timing and energy groups from the actual selection and both measured views."""
    from char_bridge import groups
    from measured_characterization_v1 import check_library_context
    from m02_archive_library_views import tokens
    from support_role_resolver import lib_groups
    master = cell['masterName']
    base = checked(cell['liberty']).read_text()
    if comparison['master'] != master or comparison['selectedLibertySha256'] != cell['liberty']['sha256']:
        raise ValueError('Power measurements belong to another selected DFF')
    sources = {'selected': ref(selected)}
    for side in ('direct', 'independent'):
        binding = cell['evidence'][side + 'Liberty']
        if binding['sha256'] != comparison['views'][side]['sha256']:
            raise ValueError('Measured Liberty differs from the registered power view')
        sources[side] = binding
    contents = {}
    counts = {}
    for name, binding in sources.items():
        text = checked(binding).read_text()
        check_library_context(text, base)
        body = lib_groups(text, 'cell')[master]
        if name == 'selected' and tokens(body) != tokens(lib_groups(base, 'cell')[master]):
            raise ValueError('Web selected DFF differs from the published cell')
        pins = lib_groups(body, 'pin')
        tables = {}
        for kind in ('timing', 'internal_power'):
            tables[kind] = sorted((pin, args, tokens(group))
                                  for pin, pin_body in pins.items()
                                  for args, group in groups(pin_body, kind))
        tables['leakage_power'] = sorted((args, tokens(group)) for args, group in groups(body, 'leakage_power'))
        contents[name] = tables
        counts[name] = {kind: len(rows) for kind, rows in tables.items()}
    matches = {side: {kind: rows == contents[side][kind] for kind, rows in contents['selected'].items()}
               for side in ('direct', 'independent')}
    from m02_7t_dff_catalog import load
    request = load(load(cell['evidence']['characterization'])['request'])
    return dict(sources=sources, groups=counts, selectedMatches=matches,
                measuredEnergy=paired_energy_readback(request,sources,comparison))


def clock_output_views(template, selected, root, *, captured=None, published_ps=None):
    """Build and STA-check clock-only derivatives of the selected library from each fixture."""
    from m02_7t_dff_catalog import load
    from m02_check_dff_clock_output import sta_clock_readback
    from m02_dff_paired_clock_producer import measurement, render

    request = parent_characterization(load(template))
    role = {'DFF_RESET': 'reset', 'DFF_SET': 'set'}[request['function']]
    if captured is None:
        arcs = measurement(request)
        source = request['pairedClockEvidence']
        expected = arcs
    else:
        if ('pairedClockEvidence' in request or published_ps is None
                or request['extractedClockEvidence'] != request['extractedDataEvidence']):
            raise ValueError('Unexpected source for supplementary clock measurements')
        source = captured
        arcs = measurement(dict(request, pairedClockEvidence=source))
        expected = {edge: dict(measuredDelayPs=row['delayPs'], measuredSlewPs=row['slewPs'])
                    for edge, row in published_ps.items()}
    published = sta_clock_readback(request, selected, expected, root/'selected')
    views = {}
    for side, fixture in [('direct', 'direct'), ('independent', 'libchar')]:
        folder = root/side
        folder.mkdir(parents=True, exist_ok=True)
        samples = {}
        values = {}
        for edge in ('rise', 'fall'):
            key = role + '-setup-' + edge + '/' + fixture + '-2300'
            sample = arcs[edge]['observations'][key]
            samples[edge] = dict(observation=key, **sample)
            values[edge] = dict(measuredDelayPs=sample['delayPs'], measuredSlewPs=sample['slewPs'])
        library = folder/'clock-output.lib'
        library.write_text(render(request, selected, values))
        views[side] = dict(samples=samples, liberty=ref(library),
                           readback=sta_clock_readback(request, library, values, folder/'sta'))
    return dict(template=template, evidence=source, selectedLiberty=ref(selected),
                selectedReadback=published, clockOnlyViews=views)


def paired_clock_readback(cell, width, selected, root):
    """Replay the published clock constraints in each Liberty used by this candidate."""
    from m02_7t_dff_catalog import load
    from m02_dff_clock_width_view import probe
    master = cell['masterName']
    report = load(cell['evidence']['characterization'])
    from m02_clock_state_binding import effective_widths, parent_request
    published = load(width['template'])
    from m02_release_state_binding import resolve
    published,_ = resolve(published,report['measurement'])
    parent_request(published,report['measurement'])
    request = parent_characterization(published)
    comparison = load(cell['evidence']['pathComparison'])
    proof = load(width['source'])
    values = width['openstaPs']
    if (master != request['master'] or master != proof['master'] or master != comparison['master']
            or request['clockWidthEvidence'] != width['source']
            or report['request']['sha256'] != width['template']['sha256']
            or comparison['requestSha256'] != width['template']['sha256']
            or comparison['selectedLibertySha256'] != cell['liberty']['sha256']
            or width.get('stateEvidence',{})!=published.get('clockStateEvidence',{})
            or values!=effective_widths(request,report['measurement'])
            or not values or not set(values) <= {'high','low'}
            or report['measurement']['clockWidths']!=dict(source=width['source'],openstaPs={level: row['openstaPs'] for level,row in proof['bounds'].items()})):
        raise ValueError('Published DFF clock constraints belong to a different measurement')
    views = {'selected':ref(selected)}
    for side in ('direct','independent'):
        view = cell['evidence'][side+'Liberty']
        if view['sha256'] != comparison['views'][side]['sha256']:
            raise ValueError('Published DFF clock view differs from power publication')
        views[side] = view
    rows = {}
    for side, view in views.items():
        library = checked(view)
        folder = root/'paired-clock-readback'/master/side
        folder.mkdir(parents=True,exist_ok=True)
        rows[side] = {level:dict(picoseconds=probe(request,library,level,value,folder),
                                 log=ref(folder/('opensta-'+level+'.log'))) for level,value in values.items()}
    return dict(workflow=cell['workflowId'],template=width['template'],source=width['source'],
                views=views,readbacks=rows)


def paired_dff_input_loads(req, cell, comparison):
    """Compare every event charge and check the three pin loads in both published libraries."""
    from math import isfinite
    from m02_7t_dff_catalog import load
    from m02_dff_input_load import readback
    master = cell['masterName']
    proof = load(req['fullEventLoadEvidence'])['cells'][master]
    events = proof['events']
    if len(events) != 36 or set(events) != set(comparison['relativeDifferences']):
        raise ValueError('Different energy and capacitance event inventories')
    pins = {req['pins'][key] for key in ('D','CLK','async')}
    maxima = {side: {pin: [] for pin in pins} for side in ('direct','independent')}
    differences = {}
    for name, event in events.items():
        charge = load(event['sources']['capacitance'])
        measured = load(charge['comparison'])
        pin = charge['physicalPin']
        if (pin != event['pin'] or pin not in pins or measured['event']['id'] != name
                or charge['stateWindows'] != event['sources']['eventEnergy']):
            raise ValueError('Input charge and event binding differ')
        values = []
        for side in maxima:
            metric = charge['paths'][side]['metric']
            value = event['paths'][side]['capacitanceF']
            if (metric != {'unit':'F','value':value} or not isfinite(value) or value < 0
                    or value != measured['results'][side]['measurement']['effectiveCapacitanceF']):
                raise ValueError('Input charge differs from the measured event')
            values.append(value)
            maxima[side][pin].append(value * 1e12)
        differences[name] = abs(values[0]-values[1])/max(*values,1e-30)
    observed = {}
    for side, role in [('direct','directLiberty'),('independent','independentLiberty')]:
        binding = cell['evidence'][role]
        if binding['sha256'] != comparison['views'][side]['sha256']:
            raise ValueError('Published input-load view differs')
        observed[side] = readback(checked(binding),master,
                                   {pin:{'maximumPf':max(values)} for pin,values in maxima[side].items()})
    return dict(events=len(events), relativeDifferences=differences, withinFivePercent=max(differences.values())<=.05,
                openstaPf=observed, source=req['fullEventLoadEvidence'])


def selected_quiet_readback(cell, request, comparison, selected, root):
    from m02_7t_dff_catalog import load
    from m02_dff_selected_quiet_producer import sources
    from m02_read_selected_dff_leakage import selected_tables
    report = load(cell['evidence']['characterization'])
    if (request['master'] != cell['masterName'] or load(report['request']) != request
            or comparison != load(cell['evidence']['pathComparison'])):
        raise ValueError('Quiet-state readback belongs to a different publication')
    request = parent_characterization(request)
    from m02_selected_full_load import paired_parent
    load_proof = load(request['fullEventLoadEvidence'])
    if load_proof.get('schemaVersion') == 'acg.m02-waveform-event-loads.v1':
        from m02_waveform_quiet_publication import native_quiet_records
        timing = load(load_proof['timingRequest'])
        expected_request = dict(timing, fullEventLoadEvidence=request['fullEventLoadEvidence'],
                                selectedQuietEvidence=request['selectedQuietEvidence'])
        if 'clockWidthEvidence' in load_proof:
            width = load(load_proof['clockWidthEvidence'])
            if load(width['request']) != timing or width['master'] != timing['master']:
                raise ValueError('Clock and leakage measurements refer to different timing sources')
            expected_request['clockWidthEvidence'] = load_proof['clockWidthEvidence']
        identity = load(load(load(request['selectedQuietEvidence'])['progress'])['inputs'])
        if (request != expected_request or identity['qualification'] != load_proof['qualification']
                or identity['request'] != load_proof['waveformRequest']):
            raise ValueError('Power and leakage proofs refer to different selected timing or waveform sources')
        native = native_quiet_records(timing,request['selectedQuietEvidence'])
        record = native['selectedQuiet']
        watts = record['watts']
        if report['measurement']['leakage'] != native['leakage']:
            raise ValueError('Published leakage record differs from selected waveforms')
    else:
        _, _, rows = sources(paired_parent(request))
        watts = {side: {key: value for key, (_, value) in states.items()} for side, states in rows.items()}
        record = dict(source=request['selectedQuietEvidence'], watts=watts)
    if report['measurement']['selectedQuiet'] != record or comparison['selectedQuiet'] != record:
        raise ValueError('Published quiet-state values differ from the bound waveforms')
    for side, role in [('direct','directLiberty'), ('independent','independentLiberty')]:
        selected_tables(request, checked(cell['evidence'][role]), watts[side])
    selected_tables(request, selected, watts['direct'])
    output = root/'selected-quiet-readback'/cell['masterName']/'verification.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    save(output, dict(**record, workflow=cell['workflowId'], selectedLibrary=ref(selected),
                      comparison=cell['evidence']['pathComparison']))
    return ref(output)


def paired_leakage_readback(cell, req, widths, root):
    from m02_dff_paired_leakage_view import build
    from m02_7t_dff_catalog import load
    master = cell['masterName']
    width = widths.get(master)
    if (width is None) != ('clockWidthEvidence' not in req):
        raise ValueError('Clock width inventory differs from the selected DFF')
    if width and (load(width['template']) != req or width['source'] != req['clockWidthEvidence']):
        raise ValueError('Clock width readback belongs to a different DFF request')
    both = width is not None and set(width['openstaPs']) == {'high','low'}
    folder = 'paired-leakage-clock-power-views' if both else 'paired-leakage-views'
    output = root/folder/master
    build(cell,output,width if both else None,verify_power=both)
    return ref(output/'verification.json')


def resolve_binding(source, point):
    if source.is_file():
        return source
    web=read(source/'web-qualification.json')
    submitted=read(source/'web-plan/managed-input.json')
    bootstrap=read(source/'raw/bootstrap.json')
    chain=read(checked(web['chain']))
    if (point!=web['coordinate'] or point!=chain['coordinate'] or point!=submitted['point']
            or point!=bootstrap['point'] or chain['post']!=200
            or chain['view']['data']['id']!=web['candidate']
            or web['library']!=submitted['receipt'] or web['library']!=bootstrap['receipt']
            or submitted['qualificationBinding']!=bootstrap['qualificationBinding']
            or checked(read(checked(submitted['supportedPlan']))['qualificationPlan']).read_bytes()!=checked(web['plan']).read_bytes()):
        raise ValueError('Prior candidate and submitted qualification settings differ')
    checked(web['library'])
    return checked(submitted['qualificationBinding'])


def dispatch_prepared(library, fixtures, binding, root, point, *, log_file=None):
    """Dispatch a complete local plan once, including after a preparation interruption."""
    web = root/'web-plan'
    submitted = read(web/'managed-input.json')
    base = read(root/(point+'-bootstrap-support-v1')/'bootstrap.json')
    if (submitted['point'] != point or submitted['receipt'] != ref(library/'receipt.json')
            or submitted['qualificationBinding'] != ref(binding)
            or any(submitted[key] != base[key] for key in ('point','receipt','qualificationBinding','bootstrap'))):
        raise ValueError('Prepared web plan differs from the selected release')
    for key, name in (('supportedCandidateConfig','supported-candidate-config.json'),
                      ('supportedPlan','candidate-manifest.json')):
        if checked(submitted[key]) != (web/name).resolve():
            raise ValueError('Prepared web plan references another staging directory')
    with (log_file or root/'web-qualification.log').open('x') as log:
        subprocess.run(['node','--import','tsx',str(fixtures/'platform-recipe-v1/verify-managed.mts'),
                        point,str(binding),str(web/'managed-input.json')],stdout=log,stderr=subprocess.STDOUT,env=platform_env(),check=True)


def submit(library, fixtures, binding, root):
    receipt = read(library/'receipt.json')
    point = receipt['coordinate']
    from m02_release_measured_libraries import POINTS
    if point not in POINTS:
        raise ValueError('Unsupported measured library coordinate')
    binding=resolve_binding(binding,point)
    height=int(point[1])
    if (receipt['settings']['assembly']['expectedSite']!=f'acg_sky130_research_w30_h{height*300}' or
            float(receipt['settings']['scale'])!=int(point[-3:])/100):
        raise ValueError('Export settings disagree with its coordinate')
    root.mkdir(parents=True,exist_ok=False)
    raw = root/'raw'
    run('m02-bootstrap-export.mjs',library,raw,'--qualification-binding',binding)
    continue_after_bootstrap(library,fixtures,binding,root,point)


def continue_after_bootstrap(library,fixtures,binding,root,point):
    raw = root/'raw'
    snapshot = read(raw/'bootstrap.json')
    if (snapshot['point']!=point or snapshot['receipt']!=ref(library/'receipt.json')
            or snapshot['qualificationBinding']!=ref(binding)):
        raise ValueError('Raw bootstrap differs from the selected coordinate, library or qualification')
    height = int(point[1])
    bootstrap = snapshot['bootstrap']
    plan = read(checked(bootstrap['qualificationPlan']))
    template, = read(checked(bootstrap['candidateConfig']))['templates']
    q = template['qualification']
    request = root/'request.json'
    save(request,dict(schemaVersion='acg.candidate-support-request.v1',branches=plan['branches'],
                      commonGds=plan['common']['gds'],policies=q['policies'],sources=q['sources']))
    reference = read(fixtures/('official-support-'+point)/'readback.json')
    official_support(request,checked(reference['platformConfig']),checked(reference['clockLog']),root/'official')
    run('m02-bootstrap-export.mjs',library,root/(point+'-bootstrap-support-v1'),root/'official/readback.json',
        '--qualification-binding',binding)
    physical = root/(point+'-physical-support-v2')
    scope = checked(read(fixtures/(point+'-physical-support-v2')/'physical-support.json')['context'])
    run(f'm02-build-{height}t-physical-support.mjs',library,scope,physical)
    role_dir=point+('-research-role-view-v2' if height==7 else '-research-role-view')
    run('m02_bind_research_roles.py',library,request,root/role_dir,
        '--physical',physical/'physical-support.json')
    load_file = fixtures/(point+'-antenna-load-v1')/'binding.json'
    measurement = read(checked(read(load_file)['inputs']['distributed']))
    views = checked(measurement['physicalViews'])
    web = root/'web-plan'
    run('m02-support-candidate-plan.mjs',root,point,web,views,load_file)
    dispatch_prepared(library, fixtures, binding, root, point)
    collect(library,root)


def selected_input_loads(release, selected):
    from m02_dff_input_load import readback
    from m02_7t_dff_catalog import load
    if release['liberty'] != ref(selected):
        raise ValueError('Input-load readback used a different selected library')
    rows = {}
    for master, cell in release['cells'].items():
        request = parent_characterization(load(cell['template']))
        binding = request.get('extractedInputLoadEvidence')
        if bool(binding) != ('inputLoadPf' in cell):
            raise ValueError('Web input-load coverage differs from selected template')
        if request.get('fullEventLoadEvidence'):
            from m02_selected_full_load import inputs, verify
            _,_,source,_ = inputs(request)
            observed = verify(request,selected,load(cell['characterization'])['measurement'])
            if observed != cell.get('fullEventLoads'):
                raise ValueError('Full input loads differ from selected characterization')
            if binding:
                expected = {p:observed['openstaPf'][p] for p in load(binding)['pins']}
                if expected != cell['inputLoadPf']:
                    raise ValueError('Selected loads for original pins differ from full measurements')
            pins = source['views']['direct']['pins']
            rows[master] = dict(template=cell['template'],source=observed['source'],
                                picofarads=observed['openstaPf'],
                                stateCounts={p:len(row['events']) for p,row in pins.items()})
        elif binding:
            pins = load(binding)['pins']
            observed = readback(selected, master, pins)
            if observed != cell['inputLoadPf']:
                raise ValueError('Web input loads differ from the selected release')
            rows[master] = dict(template=cell['template'], source=binding, picofarads=observed,
                                stateCounts={pin:len(group['states']) for pin,group in pins.items()})
    return rows


def collect(library,root,web=None,log=None):
    receipt = read(library/'receipt.json')
    point = receipt['coordinate']
    web = web or root/'web-plan'
    log = log or root/'web-qualification.log'
    root.mkdir(parents=True,exist_ok=True)
    work = Path(log.read_text().splitlines()[0])
    chain = read(work/'candidate-chain.json')
    row, = chain['checks']['data']
    candidate = chain['view']['data']['id']
    if (chain['coordinate'] != point or row['candidateId'] != candidate or row['status'] != 'checked' or
            chain['post'] != 200 or set(chain['workflowIds']) != {i['childWorkflowId'] for i in receipt['preparation']['items']}):
        raise ValueError('Web qualification does not match the selected workflows')
    stored = work/'storage/candidate-preparations'/candidate
    plan_file, = (stored/'plans').glob('qualification-*.json')
    manifest = read(web/'candidate-manifest.json')
    if ref(plan_file)['sha256'] != manifest['qualificationPlan']['sha256']:
        raise ValueError('Web candidate plan differs from the measured supported plan')
    from m02_archive_library_views import selected_release_templates
    from m02_release_data_constraints import selections
    from m02_read_dff_data_arcs import read_arcs
    from m02_7t_dff_catalog import load
    measured=selected_release_templates(library)
    release_ref=None
    if measured:
        run('m02_archive_library_views.py',library,'--candidate-plan',plan_file,'--output',root/'managed-sta')
        release_ref=ref(root/'managed-sta/merged-release-check.json')
    data_dir=root/'managed-data-sta'
    selected=checked(read(plan_file)['branches']['treatment']['liberty'])
    data={}
    for item in selections(library).values():
        master=item['master']
        data[master]=read_arcs(load(item['request']),selected,data_dir/master)
        if master in measured and measured[master][1]!=item['request']:
            raise ValueError('Different request in release and data readbacks')
    save(data_dir/'data-arcs.json',dict(release=release_ref,liberty=ref(selected),cells=data))
    verification, = (stored/'qualification'/row['id']).glob('verification-*.json')
    confirm_qualification_views(verification,plan_file)
    from m02_check_selected_latch import selected_latch
    latch_file = root/'selected-latch.json'
    save(latch_file,selected_latch(library,plan_file))
    measurement_readbacks={}
    if release_ref:
        from m02_read_selected_dff_events import compare
        release=load(release_ref)
        if release['liberty']!=ref(selected):
            raise ValueError('Web release and selected library differ')
        events={}
        for master,cell in release['cells'].items():
            if 'normalPower' in cell:
                req=parent_characterization(load(cell['template']))
                measurement=load(cell['characterization'])['measurement']
                events[master]=compare(req,selected,selected_event_power=measurement.get('selectedEventPower'))
        quiet={}
        paired_clocks={}
        widths={}
        full_loads={}
        selected_quiet={}
        assembly=load(receipt['preparation']['assembly']['manifest'])
        for master,cell in release['cells'].items():
            req=parent_characterization(load(cell['template']))
            if 'selectedQuietEvidence' in req:
                member, = [item for item in assembly['selection']['cells'] if item['masterName']==master]
                selected_quiet[master]=selected_quiet_readback(member,load(cell['template']),load(member['evidence']['pathComparison']),selected,root)
            if ('fullEventLoadEvidence' in req)!=('fullEventLoads' in cell):
                raise ValueError('Web full input loads differ from selected template')
            if 'fullEventLoadEvidence' in req:
                from m02_selected_full_load import verify as verify_full_load
                actual=verify_full_load(req,selected,load(cell['characterization'])['measurement'])
                if actual!=cell['fullEventLoads']:
                    raise ValueError('Web full input load readback differs from selected release')
                full_loads[master]=actual
                req={k:v for k,v in req.items() if k not in ('fullEventLoadEvidence','selectedQuietEvidence')}
            if ('clockWidthEvidence' in req)!=('clockWidths' in cell):
                raise ValueError('Web clock width coverage differs from selected template')
            if 'clockWidthEvidence' in req:
                from m02_archive_library_views import selected_clock_widths
                measured=load(cell['characterization'])['measurement']
                actual=selected_clock_widths(parent_characterization(load(cell['template'])),selected,measured)
                if actual!=cell['clockWidths']:
                    raise ValueError('Web clock width readback differs from selected release')
                widths[master]=dict(template=cell['template'],**actual)
            if ('pairedClockEvidence' in req)!=('pairedClockReadback' in cell):
                raise ValueError('Web clock readback differs from selected template')
            if 'pairedClockEvidence' in req:
                clock=cell['pairedClockReadback']
                checked(clock['log'])
                evidence=load(req['pairedClockEvidence'])
                paired_clocks[master]=dict(template=cell['template'],source=req['pairedClockEvidence'],
                    readback=clock,spreadPs={edge:arc['spreadPs'] for edge,arc in evidence['arcs'].items()})
                paired_clocks[master]['clockOutput']=clock_output_views(
                    cell['template'],selected,root/'paired-clock-output'/master)
            if ('extractedQuietEvidence' in req)!=('quietLeakageWatts' in cell):
                raise ValueError('Web quiet-state readback differs from selected template')
            if 'extractedQuietEvidence' in req:
                quiet[master]=dict(source=req['extractedQuietEvidence'],watts=cell['quietLeakageWatts'])
        state_data = {}
        state_pulses = {}
        for master, cell in release['cells'].items():
            request = load(cell['template'])
            if 'stateDataEvidence' in request:
                from m02_read_dff_data_arcs import verify_data_readback
                measured = load(cell['characterization'])['measurement']
                if 'asyncStateEvidence' in request:
                    from m02_async_state_liberty import effective_pulse
                    from m02_publish_dff_release import read_sta_pulse
                    bounds = effective_pulse(request,measured)
                    read_sta_pulse(checked(cell['pulseLog']),request,bounds)
                    state_pulses[master] = dict(source=request['asyncStateEvidence'],boundsPs=bounds,log=cell['pulseLog'])
                endpoints = verify_data_readback(request,measured,data[master])
                state_data[master] = dict(source=request['stateDataEvidence'],bounds=endpoints,opensta=data[master])
        if state_pulses:
            measurement_readbacks['dffAsyncState'] = state_pulses
        if state_data:
            measurement_readbacks['dffStateData'] = state_data
        loads = selected_input_loads(release, selected)
        if loads:
            load_file = root/'dff-input-loads.json'
            save(load_file, dict(candidate=candidate, coordinate=point, plan=ref(plan_file),
                                 release=release_ref, liberty=ref(selected), cells=loads))
            measurement_readbacks['dffInputLoads'] = ref(load_file)
        if selected_quiet:
            measurement_readbacks['dffSelectedQuiet']=selected_quiet
        if full_loads:
            file=root/'dff-full-event-loads.json'
            save(file,dict(candidate=candidate,coordinate=point,plan=ref(plan_file),
                           release=release_ref,liberty=ref(selected),cells=full_loads))
            measurement_readbacks['dffFullEventLoads']=ref(file)
        if widths:
            width_file=root/'dff-clock-widths.json'
            save(width_file,dict(candidate=candidate,coordinate=point,plan=ref(plan_file),
                                 release=release_ref,liberty=ref(selected),cells=widths))
            measurement_readbacks['dffClockWidths']=ref(width_file)
        if paired_clocks:
            clock_file=root/'dff-paired-clock.json'
            save(clock_file,dict(candidate=candidate,coordinate=point,plan=ref(plan_file),
                                 release=release_ref,liberty=ref(selected),cells=paired_clocks))
            measurement_readbacks['dffPairedClock']=ref(clock_file)
        if quiet:
            quiet_file=root/'dff-quiet-leakage.json'
            save(quiet_file,dict(candidate=candidate,coordinate=point,plan=ref(plan_file),
                                 release=release_ref,liberty=ref(selected),cells=quiet))
            measurement_readbacks['dffQuietLeakage']=ref(quiet_file)
        if events:
            event_file=root/'dff-normal-events.json'
            save(event_file,dict(candidate=candidate,coordinate=point,plan=ref(plan_file),
                                 release=release_ref,cells=events))
            measurement_readbacks['dffNormalEvents']=ref(event_file)
    selected_latch_record=read(latch_file)
    if 'measuredManifest' in selected_latch_record:
        latch_req=load(selected_latch_record['request'])
        if load(latch_req['capacitanceRequest']).get('powerStateReference')=='output-pin':
            from m02_read_latch_power import verify as verify_latch_power
            directory=root/'latch-power'
            proof=verify_latch_power(latch_file,directory)
            if not proof['accepted']:
                raise ValueError('Stored candidate latch power differs from measured events')
            measurement_readbacks['latchPowerReadback']=ref(directory/'power-readback.json')
            from m02_latch_paired_liberty import export_selected
            paired = root/'latch-paired-liberty'
            export_selected(latch_file,paired)
            measurement_readbacks['latchPairedLiberty']=ref(paired/'comparison.json')
    missing = {}
    for check in read(verification)['checks']:
        prefix = 'selected Liberty measurements absent: '
        if (check['branch'],check['capability'],check['status']) == ('treatment','measuredCharacterization','missing') and check.get('reason','').startswith(prefix):
            names = set(check['reason'][len(prefix):].split(','))
            cells = read(checked(receipt['preparation']['assembly']['manifest']))['selection']['cells']
            for cell in cells:
                if cell['masterName'] in names:
                    evidence = cell['evidence']
                    report = read(checked(evidence['characterization']))
                    missing[cell['masterName']] = dict(workflow=cell['workflowId'],producer=report['schemaVersion'],
                        limitations=report.get('limitations',[]),measurement=cell['evidence']['characterization'],
                        absentRegistryInputs=[role for role in ('directLiberty','charManifest','extractedNetlist','extractionEvidence','modelFiles') if not evidence.get(role)])
                    if report['schemaVersion']=='acg.dff-char-result.v1':
                        from m02_read_selected_dff_leakage import state_coverage
                        template=load(report['request'])
                        if template['master']!=cell['masterName']:
                            raise ValueError('Selected DFF leakage template belongs to a different master')
                        missing[cell['masterName']]['selectedLeakageStates']=state_coverage(template,selected)
                    if report.get('pairedViews') and report['schemaVersion']=='acg.dff-char-result.v1':
                        master=cell['masterName']
                        req=parent_characterization(load(release['cells'][master]['template']))
                        if master in measurement_readbacks.get('dffAsyncState',{}):
                            pulse_row=measurement_readbacks['dffAsyncState'][master]
                            pulse_row['platformReplay']=check_qualified_pulse(load(report['request']),ref(selected),cell,check,pulse_row['boundsPs'])
                        if 'releaseStateEvidence' in template:
                            measurement_readbacks.setdefault('dffReleaseStateReplay',{})[master] = check_qualified_release(
                                template,ref(selected),cell,check,release['cells'][master])
                        if 'clockStateEvidence' in template:
                            from m02_release_state_binding import resolve
                            clock_template,_ = resolve(template,report['measurement'])
                            measurement_readbacks.setdefault('dffClockStateReplay',{})[master] = check_qualified_clocks(
                                clock_template,ref(selected),cell,check,widths[master])
                        comparison=load(evidence['pathComparison'])
                        if (missing[master]['absentRegistryInputs'] or comparison['master']!=master
                                or comparison['requestSha256']!=report['request']['sha256']
                                or comparison['loadEvidenceSha256']!=req['fullEventLoadEvidence']['sha256']
                                or comparison['selectedLibertySha256']!=cell['liberty']['sha256']
                                or comparison['eligibleForFlow'] is not False):
                            raise ValueError('Paired DFF power attachments differ from selected workflow')
                        missing[master].update(verifiedEnergyEvents=len(comparison['relativeDifferences']),
                                               selectedTableReadback=selected_dff_tables(selected,cell,comparison),
                                               pathComparison=evidence['pathComparison'],
                                               pairedInputLoads=paired_dff_input_loads(req,cell,comparison))
                        if req.get('clockWidthEvidence'):
                            missing[master]['pairedClockWidths']=paired_clock_readback(cell,widths[master],selected,root)
                        if req.get('selectedQuietEvidence'):
                            missing[master]['pairedLeakageReadback']=selected_quiet[master]
                        elif req.get('extractedQuietEvidence'):
                            missing[master]['pairedLeakageReadback']=paired_leakage_readback(cell,req,widths,root)
            latch_master = selected_latch_record['master']
            if latch_master in missing and 'publishedPaths' in selected_latch_record:
                latch = missing[latch_master]
                if latch['workflow'] != selected_latch_record['workflow'] or latch['absentRegistryInputs']:
                    raise ValueError('Paired latch registry attachments or selected workflow differ')
                latch['verifiedMetrics'] = selected_latch_record['publishedPaths']['verifiedMetrics']
                latch['unmeasuredLimits'] = selected_latch_record['publishedPaths']['unmeasuredLimits']
                latch['pathComparison'] = selected_latch_record['publishedPaths']['comparison']
            if names != set(missing):
                raise ValueError('Unresolved missing measurement master')
    save(root/'web-qualification.json',dict(**measurement_readbacks,missingTreatmentMeasurements=missing,latchReadback=ref(latch_file),candidate=candidate,coordinate=point,library=ref(library/'receipt.json'),
         chain=ref(work/'candidate-chain.json'),plan=ref(plan_file),verification=ref(verification),
         checks=row['checks'],dataReadback=ref(root/'managed-data-sta/data-arcs.json'),releaseReadback=release_ref))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('library','fixtures','binding','output'):
        p.add_argument(key,type=Path,help='Qualification binding file or prior checked web output from this coordinate' if key=='binding' else None)
    p.add_argument('--data-index',type=Path,help='Post-layout data-constraint measurement index')
    p.add_argument('--independent',type=Path,help='Directory containing independent verification of both DFFs')
    args = p.parse_args()
    if bool(args.data_index) != bool(args.independent):
        p.error('--data-index and --independent must be supplied together')
    index = args.data_index.resolve(strict=True) if args.data_index else None
    independent = args.independent.resolve(strict=True) if args.independent else None
    submit(*(value.resolve() for value in (args.library,args.fixtures,args.binding,args.output)))
    if index:
        from m02_compare_dff_data_arcs import verify_candidate
        verify_candidate(args.output.resolve()/'web-qualification.json',index,independent,
                         args.output.resolve()/'independent-data-check.json')
