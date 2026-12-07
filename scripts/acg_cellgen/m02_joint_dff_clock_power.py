"""Read measured propagation timing, pulse widths and power from each DFF measurement path."""
from dff_producer import require
from m02_7t_dff_catalog import load, ref, save
from m02_check_dff_clock_output import sta_clock_readback
from m02_dff_clock_width_view import probe as probe_width
from m02_dff_input_load import readback as read_input_loads
from m02_async_output_arc import sta_assertion
from m02_selected_assertion_timing import compare as compare_assertion
from m02_dff_full_power_view import extend, control_power
from m02_dff_normal_power_view import probe as probe_power
from m02_dff_paired_clock_producer import render
from m02_dff_quiet_leakage import quiet_states, state_id
from m02_dff_quiet_leakage_view import probe as probe_quiet
from m02_ibex_finish_from_floorplan import checked
from m02_read_selected_dff_events import table_values
from m02_read_selected_dff_leakage import read_tables


def read_constraints(request, library, data, timing, side, attachment, cell, work):
    from m02_publish_dff_release import sta_pulse_readback, sta_readback
    from m02_read_dff_data_arcs import read_arcs
    measured = read_arcs(request,library,work/'data')
    role = {'DFF_RESET':'reset','DFF_SET':'set'}[request['function']]
    for arc,value in measured['picoseconds'].items():
        row = data['arcs'][role+'-'+arc]
        independent = load(row['independent'])
        expected = row['extractedFailPassPs'] if side == 'direct' else independent['bracketPs']
        require(row['workflow'] == cell['workflowId'] and row['master'] == request['master']
                and row['evidence'] == request['extractedDataEvidence']['arcs'][arc]
                and row['accepted'] and row['pairedViews'][side]['liberty'] == attachment
                and value == row['pairedViews'][side]['picoseconds'] and abs(value-expected[1])<.001,
                'Data constraint differs from measured endpoint: '+arc)
    release = timing['extractedRelease']
    require(release['evidence'] == request['releaseEvidence']
            and timing['extractedPulse']['evidence'] == request['extractedPulseEvidence'],
            'Different asynchronous timing measurement')
    values, log = sta_readback(request,library,release['passSeconds'],work/'async')
    pulse = timing['extractedPulse']
    pulse_log = sta_pulse_readback(request,library,pulse,work/'async')
    return dict(data=measured,releaseSeconds=values,releaseLog=ref(log),asyncLowPs=pulse['passPs'],pulseLog=pulse_log)


def build(qualification, capture, output):
    web = load(qualification)
    clock = load(capture)
    release = load(web['releaseReadback'])
    request = load(clock['template'])
    master = request['master']
    require(clock['qualification'] == qualification and clock['selectedLiberty'] == release['liberty']
            and release['cells'][master]['template'] == clock['template'], 'Different clock capture or selected cell')
    delivery = load(clock['delivery'])
    data = load(delivery['data'])
    require(delivery['qualification'] == data['qualification'] == qualification
            and data['selectedLiberty'] == release['liberty'] and data['candidate'] == web['candidate'],
            'Different data constraint selection')
    selected = load(load(web['library'])['preparation']['assembly']['manifest'])['selection']
    cell, = [item for item in selected['cells'] if item['masterName'] == master]
    evidence = cell['evidence']
    recorded = load(evidence['characterization'])
    comparison = load(evidence['pathComparison'])
    require(load(recorded['request']) == request and comparison['selectedLibertySha256'] == cell['liberty']['sha256']
            and comparison['requestSha256'] == recorded['request']['sha256']
            and comparison['loadEvidenceSha256'] == request['fullEventLoadEvidence']['sha256'],
            'Different event measurement parent')
    quiet_ref = web.get('dffSelectedQuiet', {}).get(master)
    if quiet_ref is None:
        quiet_ref = web['missingTreatmentMeasurements'][master]['pairedLeakageReadback']
    quiet = load(quiet_ref)
    require(quiet['workflow'] == cell['workflowId'], 'Different leakage workflow')
    widths = load(web['dffClockWidths'])['cells'][master]
    require(widths['template'] == clock['template'] and widths['source'] == request['clockWidthEvidence']
            and set(widths['openstaPs']) == {'high','low'}, 'Different clock width source')
    states = {state_id(s): s for s in quiet_states('rising_'+request['asyncControl']['kind']+'_dff',0)}
    measured = load(request['fullEventLoadEvidence'])['cells'][master]
    waveform = load(clock['evidence'])
    role = {'DFF_SET':'set','DFF_RESET':'reset'}[request['function']]
    require(waveform['cell'] == role and waveform['request'] == request['extractedDataEvidence']['baseRequest']
            and waveform['stable'] and clock['role'] == role, 'Different clock waveform source')
    output.mkdir(parents=True, exist_ok=True)
    assertion = compare_assertion(checked(qualification),output/'assertion-source.json',
                                  kind=request['asyncControl']['kind'])
    row = assertion['cells'][master]
    require(row['template'] == clock['template'] and assertion['liberty'] == release['liberty']
            and row['withinFivePercent'] and not row.get('selectedArcMissing'),
            'Missing selected asynchronous output measurement')
    assertion_key = ('selectedAssertion' if 'selectedAssertionEvidence' in request else
                     'wideAssertion' if 'wideAssertionEvidence' in request else 'extractedAssertion')
    require(assertion_key in recorded['measurement'], 'Missing selected assertion timing source')
    results = {}
    for side, attachment_role in [('direct','directLiberty'), ('independent','independentLiberty')]:
        attachment = evidence[attachment_role]
        require(attachment['sha256'] == comparison['views'][side]['sha256'], 'Different measured power attachment')
        if 'views' in quiet:
            source = quiet['views'][side]
            require(source['source'] == attachment and quiet['clockWidthEvidence'] == widths['source'],
                    'Different leakage or pulse-width parent')
            base = checked(source['liberty'])
            watts = source['openstaWatts']
        else:
            require(quiet['comparison'] == evidence['pathComparison'] and quiet['source'] == request['selectedQuietEvidence'],
                    'Different published quiet states')
            base = checked(attachment)
            watts = quiet['watts'][side]
        require(states.keys() == watts.keys() and len(states) == 12, 'Missing leakage state')
        work = output/side
        work.mkdir(exist_ok=True,parents=True)
        target = work/'candidate.lib'
        samples = clock['clockOnlyViews'][side]['samples']
        fixture = 'direct' if side == 'direct' else 'libchar'
        for edge in ('rise','fall'):
            key = role+'-setup-'+edge+'/'+fixture+'-2300'
            require(samples[edge] == dict(observation=key, **waveform['arcs'][edge]['observations'][key]),
                    'Clock sample belongs to a different measurement path')
        expected = {edge:dict(measuredDelayPs=row['delayPs'],measuredSlewPs=row['slewPs']) for edge,row in samples.items()}
        text = render(request, base, expected)
        if target.exists():
            require(target.read_text() == text, 'Existing joint clock and power library differs')
        else:
            target.write_text(text)
        readings = sta_clock_readback(request,target,expected,work/'clock')
        require(readings['picoseconds'] == clock['clockOnlyViews'][side]['readback']['picoseconds'],
                'Different clock propagation readback')
        rendered, events, allocation, ledger = extend(text,request,measured,side)
        require(table_values(rendered,request,paired=False) == table_values(text,request,paired=False)
                and {k:v['joules'] for k,v in ledger.items()} == comparison['pathRecords'][side]
                and len(ledger)==36, 'Different measured event tables')
        require(read_tables(request,target) == read_tables(request,base), 'Clock rendering changed leakage tables')
        static = probe_quiet(target, request, {k:(s,watts[k]) for k,s in states.items()},work)
        powers = work/'dynamic'
        powers.mkdir(exist_ok=True)
        dynamic = probe_power(target,request,events,allocation,powers) + control_power(target,request,measured,side,powers)
        bounds = {level:probe_width(request,target,level,width,work) for level,width in widths['openstaPs'].items()}
        constraints = read_constraints(request,target,data,recorded['measurement'],side,attachment,cell,work)
        assertion_readback = sta_assertion(request,target,recorded['measurement'][assertion_key],work/'assertion')
        require(all(assertion_readback[k] == row['opensta'][k] for k in ('delayPs','slewPs')),
                'Derived view changed asynchronous output timing')
        pins = measured['views'][side]['pins']
        require(set(pins) == {request['pins'][k] for k in ('CLK','D','async')}, 'Incomplete DFF input loads')
        input_loads = read_input_loads(target,master,pins)
        results[side] = dict(assertion=dict(readback=assertion_readback,measured=row['paths'][side]),
                             inputLoadPf=input_loads,constraints=constraints,source=ref(base),liberty=ref(target),clock=readings,clockWidthsPs=bounds,
                             quietWatts=static,quietLog=ref(work/'opensta.log'),events=len(ledger),eventPowerChecks=dynamic)
    save(output/'verification.json',dict(qualification=qualification,clockCapture=capture,comparison=evidence['pathComparison'],
         assertionSource=ref(output/'assertion-source.json'),leakage=quiet_ref,master=master,views=results))
