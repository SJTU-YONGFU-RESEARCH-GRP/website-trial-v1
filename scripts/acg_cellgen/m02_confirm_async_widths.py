"""Confirm the selected DFF asynchronous pulse bracket with LibCharX-generated benches."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig
from libcharx.sequential_characterization import _assemble_bench, _pwl
from dff_producer import netlist_ports, ref, require
from m02_ibex_finish_from_floorplan import checked, save
from m02_measure_async_pulse import classify
from m02_publish_dff_release import read_sta_pulse, sta_pulse_readback, sta_readback
from m02_pulse_recapture import classify_recapture
from m02_verify_async_pulse import verify_sweep


def load(binding):
    return json.loads(checked(binding).read_text())


def bench(req, width, load_ff):
    p = req['pins']
    ports = netlist_ports(req['extractedNetlist']['path'], req['cellName'])
    directions = {p['Q']: PinDirection.OUTPUT, p['VDD']: PinDirection.POWER, p['VSS']: PinDirection.GROUND}
    cell = CellConfig(name=req['cellName'], netlist_path=req['extractedNetlist']['path'],
                      pins=[PinConfig(name=n, direction=directions.get(n, PinDirection.INPUT)) for n in ports],
                      is_sequential=True, clock_pin=p['CLK'],
                      sequential=SequentialCellConfig(data_pin=p['D'], output_pin=p['Q'], next_state=p['D']))
    def source(edges):
        return _pwl(initial_v=0, transitions=[(t*1e-12, v, 12e-12) for t,v in edges], tstop_s=16e-9)
    sources = {p['D']: '1.8' if req['asyncControl']['kind']=='reset' else '0',
               p['CLK']: source([(2000,1.8),(4000,0),(12000,1.8)]),
               p['async']: source([(1000,1.8),(6000,0),(6000+width,1.8)])}
    deck = _assemble_bench(cell=cell, ports=ports, includes=[req['modelEntry']['path']],
                           vdd=1.8, temp_c=25, output_pin=p['Q'], load_f=load_ff*1e-15,
                           input_sources=sources, tstop_s=16e-9, title='async pulse recapture',
                           extra_saved_pins=[p['D'],p['async']])
    require(deck.endswith('.end\n'), 'unexpected LibCharX output')
    vectors = ' '.join('v('+p[k]+')' for k in ('Q','CLK','async','D'))
    return deck[:-5]+f'.options method=gear maxord=2\n.control\nset wr_singlescale\nset numdgt=17\ntran 5p 16n 0 5p\nwrdata waveform.dat {vectors}\nquit\n.endc\n.end\n'


def endpoint(folder, req, width, bounds, classify_wave, previous=None):
    folder.mkdir(parents=True, exist_ok=True)
    receipt = folder/'trial.json'
    deck = bench(req, width, bounds['loadFf'])
    if receipt.exists() or previous is not None:
        trial = json.loads(receipt.read_text()) if receipt.exists() else dict(load(previous), reusedFrom=previous)
        if 'reusedFrom' in trial:
            source = load(trial['reusedFrom'])
            require(all(source[k]==trial[k] for k in ('deck','log','waveform','state')),
                    'reused trial differs from its source')
        require(checked(trial['deck']).read_text()==deck, 'cached bench differs')
        checked(trial['log'])
        wave = checked(trial['waveform'])
    else:
        work = Path(tempfile.mkdtemp(prefix='attempt-', dir=folder))
        netlist = work/'independent.cir'
        netlist.write_text(deck)
        wave = work/'waveform.dat'
        log = work/'ngspice.log'
        with log.open('w') as stream:
            subprocess.run([str(checked(req['ngspice'])), '-b', netlist.name], cwd=work, stdout=stream,
                           stderr=subprocess.STDOUT, check=True, timeout=900,
                           env=dict(os.environ, HOME=str(work), SPICE_SCRIPTS=str(checked(req['spinit']).parent),
                                    OMP_NUM_THREADS='1'))
        trial = dict(deck=ref(netlist), waveform=ref(wave), log=ref(log))
    state = classify_wave(wave, width, req['asyncControl']['kind']=='set')
    require(trial.get('state',state)==state, 'cached pulse classification differs')
    trial.update(state=state)
    save(receipt, trial)
    return dict(widthPs=width, state=state, trial=ref(receipt))


def state_endpoints(request, row):
    from m02_async_state_contract import verify
    from m02_async_state_liberty import effective_pulse
    bounds = effective_pulse(request,load(row['characterization'])['measurement'])
    binding = request['asyncStateEvidence']
    proof = verify(checked(binding))
    endpoints = []
    for label in ('fail','pass'):
        width = bounds[label+'Ps']
        trials = {}
        for side,entry in proof['paths'].items():
            values = entry['bracket'][label+'Trials']
            require(all(abs(trial['coordinateSeconds']*1e12-width)<.001 for trial in values),
                    'Contract endpoint differs from the selected pulse value')
            trials[side] = [trial['rawMeasurement'] for trial in values]
        endpoints.append(dict(widthPs=width,state=label,matches=True,trials=trials))
    return bounds,endpoints


def selected_state_pulse(web, request, release_cell, bounds):
    master = request['master']
    published = web.get('dffAsyncState',{}).get(master,{})
    require(published.get('source')==request['asyncStateEvidence'] and published.get('boundsPs')==bounds
            and published.get('log')==release_cell['pulseLog'],
            'Web asynchronous pulse differs from the selected cell')
    missing = web.get('missingTreatmentMeasurements',{}).get(master)
    from m02_web_candidate_from_release import check_qualified_pulse
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    cell, = [item for item in assembly['selection']['cells'] if item['masterName']==master]
    verification, = [item for item in load(web['verification'])['checks']
                     if item['branch']=='treatment' and item['capability']=='measuredCharacterization']
    # A fully admitted library uses the registry's complete measurement proof.
    # The platform emits per-cell diagnostic replays only on incomplete coverage.
    if verification['status']=='pass' and not verification.get('verifiedDffEventTables'):
        require(missing is None and 'platformReplay' not in published, 'Unexpected diagnostic for a fully admitted library')
        return None
    selected = load(web['plan'])['branches']['treatment']['liberty']
    proof = check_qualified_pulse(request,selected,cell,verification,bounds)
    require((missing is None or proof['workflow']==missing['workflow']) and published.get('platformReplay',proof)==proof,
            'Web asynchronous pulse belongs to a different platform replay')
    return proof


def confirm(web_path, out, prior_path=None):
    web = json.loads(web_path.read_text())
    release = load(web['releaseReadback'])
    liberty = load(web['plan'])['branches']['treatment']['liberty']
    checked(liberty)
    require(release['coordinate']==web['coordinate'] and release['liberty']==liberty, 'wrong selected library')
    identity = dict(qualification=ref(web_path), release=web['releaseReadback'], liberty=liberty)
    inputs = out/'inputs.json'
    if inputs.exists():
        require(json.loads(inputs.read_text())==identity, 'output belongs to different selected inputs')
    elif (out/'comparison.json').exists():
        previous = json.loads((out/'comparison.json').read_text())
        require(previous['qualification']==identity['qualification'] and previous['liberty']==liberty,
                'existing comparison belongs to different selected inputs')
    elif any(out.glob('DFF_*')):
        raise ValueError('Previous partial run has no selected input record')
    save(inputs, identity)
    previous_cells = {}
    if prior_path:
        previous = json.loads(prior_path.read_text())
        parent = load(previous['qualification'])
        parent_release = load(parent['releaseReadback'])
        require(previous['matches'] and parent['coordinate']==previous['coordinate']==web['coordinate']
                and previous['liberty']==parent_release['liberty']==load(parent['plan'])['branches']['treatment']['liberty'],
                'previous comparison is from a different coordinate or library')
        for cell in previous['cells'].values():
            source = load(cell['template'])
            require(parent_release['cells'][source['master']]['template']==cell['template']
                    and source['extractedPulseEvidence']==cell['sweep'], 'previous DFF sweep differs')
            previous_cells[source['master']] = cell
    results = {}
    selected_checks = {}
    for name,row in release['cells'].items():
        req = load(row['template'])
        master = 'DFF_'+req['asyncControl']['kind'].upper()
        require(master==req['function'] and master in ('DFF_RESET','DFF_SET') and master not in results and name==req['cellName']==req['master'],
                'unexpected release cell')
        binding = req['extractedPulseEvidence']
        sweep = load(binding)
        original = load(sweep['request'])
        require(all(req.get(k)==v for k,v in original.items()) and
                req['conditions']==dict(corner='tt', temperatureC=25, vddV=1.8) and req['modelSection'] is None,
                'pulse experiment differs from selected request')
        bounds = verify_sweep(original,binding)
        if 'asyncStateEvidence' in req:
            bounds,state_trials = state_endpoints(req,row)
            qualified = selected_state_pulse(web,req,row,bounds)
        read_sta_pulse(checked(row['pulseLog']),req,bounds)
        fixture = out/master/'selected-sta'
        fixture.mkdir(parents=True,exist_ok=True)
        selected_liberty = checked(liberty)
        release_seconds, release_log = sta_readback(req,selected_liberty,row['seconds'],fixture)
        pulse_log = sta_pulse_readback(req,selected_liberty,bounds,fixture)
        selected_checks[master] = dict(master=name,template=row['template'],sweep=binding,
                                       failPs=bounds['failPs'],passPs=bounds['passPs'],pulseLog=pulse_log,
                                       releaseSeconds=release_seconds,releaseLog=ref(release_log))
        if 'asyncStateEvidence' in req:
            selected_checks[master]['asyncStateEvidence'] = req['asyncStateEvidence']
            if qualified:
                selected_checks[master]['platformReplay'] = qualified
            results[master] = dict(template=row['template'],sweep=binding,asyncStateEvidence=req['asyncStateEvidence'],
                                   pulseLog=row['pulseLog'],endpoints=state_trials)
            continue
        classifier = classify_recapture if sweep['protocol']==ref(Path(__file__).with_name('m02_pulse_recapture.py').resolve()) else classify
        earlier = previous_cells.get(name)
        reusable = {}
        if earlier and earlier['sweep']==binding and 'asyncStateEvidence' not in earlier:
            reusable = {e['widthPs']:e['trial'] for e in earlier['endpoints']}
            require(set(reusable)=={bounds['failPs'],bounds['passPs']}, 'previous endpoints differ')
        endpoints = []
        for key,expected in [('failPs','pulse-failed'),('passPs','retained-and-recaptured')]:
            width = bounds[key]
            entry = endpoint(out/master/str(width), req, width, bounds, classifier, reusable.get(width))
            entry.update(expected=expected, matches=entry['state']==expected)
            endpoints.append(entry)
        results[master] = dict(template=row['template'], sweep=binding, pulseLog=row['pulseLog'], endpoints=endpoints)
    require(set(results)=={'DFF_SET','DFF_RESET'}, 'both DFFs required')
    matches = all(e['matches'] for cell in results.values() for e in cell['endpoints'])
    save(out/'comparison.json',dict(qualification=ref(web_path), liberty=liberty, coordinate=web['coordinate'],
                                    cells=results, matches=matches))
    require(matches, 'independent pulse endpoint differs; inspect comparison.json')
    save(out/'selected-pulse-readback.json',dict(candidate=web['candidate'],qualification=identity['qualification'],
         liberty=liberty,comparison=ref(out/'comparison.json'),cells=selected_checks))


def confirm_ibex(web_path, out, inputs_path):
    from m02_ibex_synthesis_from_export import final_async_timing
    web = json.loads(web_path.read_text())
    inputs = json.loads(inputs_path.read_text())
    comparison = json.loads((out/'comparison.json').read_text())
    fresh = json.loads((out/'selected-pulse-readback.json').read_text())
    require(fresh['candidate']==web['candidate'] and fresh['qualification']==ref(web_path)
            and fresh['liberty']==comparison['liberty'] and fresh['comparison']==ref(out/'comparison.json')
            and set(fresh['cells'])=={'DFF_RESET','DFF_SET'}, 'Selected pulse readback differs from Ibex candidate')
    selected = load(web['releaseReadback'])
    backend = load(inputs['releaseCheck'])
    liberty = checked(inputs['views']['liberty'])
    # Follow the same ordered Liberty transformations as prepare_views, including
    # older preparations that omitted either optional transformation.
    receipt = checked(web['library'])
    exported = receipt.parent/'export/merged.lib'
    source = ref(exported)
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    require(source['sha256']==assembly['outputs']['liberty']['sha256'],
            'Exported Liberty differs from the selected assembly')
    if inputs.get('bufferDomain'):
        domain = inputs['bufferDomain']
        require(domain['source']==source, 'Different buffer-domain input library')
        source = ref(checked(domain['output']))
    require(backend['liberty']==source, 'Release measurements used a different base library')
    if inputs.get('dffEventPower'):
        power = inputs['dffEventPower']
        require(power['base']==source, 'Different event-power input library')
        source = ref(checked(power['output']))
    require(inputs['views']['liberty']==source, 'Final timing input differs from the prepared library')
    require(comparison['matches'] and comparison['qualification']==ref(web_path)
            and comparison['liberty']==selected['liberty']==load(web['plan'])['branches']['treatment']['liberty']
            and inputs['receipt']==web['library']
            and inputs['coordinate']==web['coordinate']==backend['coordinate']
            and inputs['finalDffTiming']['liberty']==ref(liberty)
            and inputs['finalDffTiming']['releaseCheck']==inputs['releaseCheck']
            and all(inputs['resolved'][key]==[str(liberty)] for key in
                    ('LIB_FILES','BC_LIB_FILES','WC_LIB_FILES','TC_LIB_FILES')),
            'Ibex input selection differs from pulse experiment')
    require(set(selected['cells'])==set(backend['cells']) and len(backend['cells'])==2,
            'Ibex selected a different DFF pair')
    folder = inputs_path.parent/'independent-async-width-readback'
    folder.mkdir(exist_ok=True)
    cells = {}
    for master,row in backend['cells'].items():
        req = load(row['template'])
        role = req['function']
        tested = comparison['cells'][role]
        require(row['template']==selected['cells'][master]['template']==tested['template']
                and row['characterization']==selected['cells'][master]['characterization']
                and req['master']==master and req['extractedPulseEvidence']==tested['sweep'],
                'Ibex timing measurement differs for '+master)
        observed = final_async_timing(req,row,liberty,folder/master)
        failed,passed = tested['endpoints']
        selected_cell = fresh['cells'][role]
        require(selected_cell['template']==tested['template'] and selected_cell['sweep']==tested['sweep']
                and selected_cell['master']==master and selected_cell['failPs']==failed['widthPs']
                and selected_cell['passPs']==passed['widthPs'], 'Different selected pulse bracket')
        read_sta_pulse(checked(selected_cell['pulseLog']),req,selected_cell)
        if 'asyncStateEvidence' in req:
            bounds,trials = state_endpoints(req,row)
            require(tested['asyncStateEvidence']==req['asyncStateEvidence']==selected_cell['asyncStateEvidence']
                    and tested['endpoints']==trials and observed['lowPulsePs']==bounds['passPs'],
                    'Ibex asynchronous state endpoint differs from the repeated trial')
        else:
            require('asyncStateEvidence' not in tested and failed['matches'] and passed['matches']
                    and failed['state']=='pulse-failed' and passed['state']=='retained-and-recaptured'
                    and passed['widthPs']==observed['lowPulsePs'] and 0 < passed['widthPs']-failed['widthPs'] <= 10,
                    'Ibex and independent endpoints differ')
        cells[role] = dict(master=master, failPs=failed['widthPs'], passPs=observed['lowPulsePs'],
                           opensta=observed['pulseLog'])
        if 'asyncStateEvidence' in req:
            platform = selected_state_pulse(web,req,selected['cells'][master],bounds)
            require(platform==selected_cell.get('platformReplay'), 'Ibex platform replay differs from web selection')
            cells[role]['asyncStateEvidence'] = tested['asyncStateEvidence']
            if platform:
                cells[role]['platformReplay'] = platform
    save(folder/'verification.json',dict(candidate=web['candidate'], coordinate=web['coordinate'],
         inputs=ref(inputs_path), liberty=ref(liberty), comparison=ref(out/'comparison.json'), cells=cells))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('qualification',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--reuse',type=Path,help='Replay an earlier candidate comparison when the selected extracted sweep is identical')
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument('--prepare-ibex', type=Path, metavar='DIRECTORY',
                         help='Prepare or verify Ibex inputs from this web candidate and check its pulse widths')
    backend.add_argument('--ibex-inputs',type=Path,help='Check the measured passing endpoints against the actual synthesis library')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output/'.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        confirm(args.qualification.resolve(), args.output.resolve(), args.reuse)
        inputs = args.ibex_inputs
        if args.prepare_ibex:
            web = json.loads(args.qualification.read_text())
            library = checked(web['library']).parent
            directory = args.prepare_ibex.resolve()
            inputs = directory/'inputs.json'
            command = [sys.executable, str(Path(__file__).with_name('m02_ibex_synthesis_from_export.py')),
                       str(library), str(directory), '--measured-buffer-domain', '--prepare-only']
            if inputs.is_file():
                command.append('--resume-prepared')
            subprocess.run(command, check=True)
        if inputs:
            confirm_ibex(args.qualification.resolve(),args.output.resolve(),inputs.resolve())
