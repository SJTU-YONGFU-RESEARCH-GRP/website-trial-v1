"""Bind a folded 7T DFF to its point's schematic, routed RC, and threshold model."""
import argparse
from decimal import Decimal
import fcntl
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import dff_producer
import dff_producer_request as measurement
from m02_7t_dff_catalog import load, read, ref, verify
from m02_7t_fold_inverter import access_directory
from m02_7t_fold_inverter_measure import check_latch_function
from m02_dff_variant_request import prepare
from m02_ibex_finish_from_floorplan import checked, save


def setup(campaign, point, function, out):
    design_file=campaign/'sampled-cell-identities.json'
    design=read(design_file)
    variables,=[p['variables'] for p in design['points'] if p['pointId']==point]
    entry,=[c for c in load(design['catalog'])['cells'] if c['height']==7 and c['function']==function]
    template=load(entry['config'])['charRuntime']['bridgeTemplate']
    source=load(template)
    layout=access_directory(campaign,point,function)
    electrical=layout/'electrical'/point
    extraction=ref(electrical/'extracted-dff.json')
    extracted=load(extraction)
    physical=load(load(extracted['route'])['source'])
    plan=load(physical['plan'])
    cell=extracted['master']
    if (source['function']!=function or cell!=source['cellName'] or cell!=plan['master']
            or extracted['point']!=point or extracted['variables']!=variables or extracted['design']!=ref(design_file)
            or extracted['route']!=ref(layout/'route.json') or physical['point']!=point or physical['gds']!=extracted['gds']):
        raise ValueError('Routed DFF differs from its catalog cell or design point')
    check_latch_function(electrical,extracted,function)
    functional=ref(electrical/'functional.json')
    schematic=plan['source']['netlist']
    lines=checked(schematic).read_bytes().splitlines(keepends=True)
    stripped=[line for line in lines if not line.startswith(b'*.PININFO ')]
    if len(stripped)!=len(lines)-1 or b''.join(stripped)!=checked(source['netlist']).read_bytes():
        raise ValueError('Pin-annotated DFF schematic differs from validated source')
    ev=load(physical['lefEvidence'])
    pv=load(physical['pv'])
    rc=load(extracted['extraction'])
    if (ev['netlistSha256']!=schematic['sha256'] or ev['lefSha256']!=physical['lef']['sha256']
            or ev['gdsSha256']!=extracted['gds']['sha256'] or rc['gdsSha256']!=ev['gdsSha256']
            or rc['status']!='PASS' or not rc['parasiticsIncluded'] or rc['extractedNetlistSha256']!=extracted['netlist']['sha256']
            or not pv['pass'] or pv['gds_hash']!='sha256:'+ev['gdsSha256'] or pv['source_netlist_hash']!='sha256:'+schematic['sha256']):
        raise ValueError('DFF physical, schematic or extraction bindings differ')
    for key in ('leakageEvidence','timingEvidence'):
        source.pop(key)
    source.update(netlist=schematic,gds=physical['gds'],lef=physical['lef'],lefEvidence=physical['lefEvidence'],
                  pvSummary=physical['pv'],extractionEvidence=extracted['extraction'],extractedNetlist=extracted['netlist'],
                  sourceProvenance=dict(kind='routed-metal-derivative',point=point,variables=variables,
                      design=ref(design_file),originalRequest=template,routedAccess=extracted['route'],
                      extraction=extraction,postLayoutFunction=functional,platformManifest=extracted['modelManifest']))
    nominal=out/'routed-source.json'
    if nominal.exists():
        if read(nominal)!=source: raise ValueError('Stored source differs from selected DFF')
    else:
        measurement.build(source,nominal)
    manifest=extracted['modelManifest']
    sample=out/'sample'
    prepare(nominal,checked(manifest),manifest['sha256'],Decimal(str(variables['vth0Scale'])),sample,resume=True)
    return sample/'request.base.json'


def verify_leakage_log(evidence):
    raw = checked(evidence['log']).read_text()
    entries = re.findall(r'^\s*(cb_s\d+_[iv]\d+)\s*=\s*([^\s]+)',raw,re.MULTILINE)
    measured = dict(entries)
    samples = range(len(measurement.SAMPLES))
    names = {f'cb_s{i}_{signal}{j}' for i in range(4) for signal in ('i','v') for j in samples}
    if set(measured) != names or len(entries) != len(names):
        raise ValueError('Incomplete or duplicate DFF leakage readings')
    states = evidence['states']
    if len(states) != 4:
        raise ValueError('Expected four DFF leakage states')
    for i,state in enumerate(states):
        power = [-evidence['conditions']['vddV']*float(measured[f'cb_s{i}_i{j}']) for j in samples]
        volts = [float(measured[f'cb_s{i}_v{j}']) for j in samples]
        if ((state['q'],state['d'],state['clk']) != (i//2,i%2,0)
                or state['sampleLeakageWatts'] != power or state['leakageWatts'] != power[-1]
                or state['sampleOutputVolts'] != volts):
            raise ValueError('DFF leakage state differs from the native log')


def verify_timing_brackets(evidence):
    groups = {}
    for trial in evidence['trials']:
        groups.setdefault(trial['kind']+'_'+trial['outputDirection'],[]).append(trial)
    expected = {'setup_rise','setup_fall','hold_rise','hold_fall'}
    if groups.keys() != expected or evidence['searches'].keys() != expected:
        raise ValueError('Incomplete DFF timing search groups')
    for name, trials in groups.items():
        record = evidence['searches'][name]
        # The producer follows the baseline and search with two repeats and two directed probes.
        search = trials[1:-4]
        failures = [t['offsetSeconds'] for t in search if t['pass'] is False]
        passes = [t['offsetSeconds'] for t in search if t['pass'] is True]
        if not failures or not passes:
            raise ValueError('Missing measured DFF timing bracket for '+name)
        low, high = max(failures), min(passes)
        repeats, probes = trials[-4:-2], trials[-2:]
        if (not 0 < high-low <= 1e-12 or (low,high) != (record['failOffsetSeconds'],record['passOffsetSeconds'])
                or trials[0]['clockToQSeconds'] != record['baselineClockToQSeconds']
                or [t['trial'] for t in repeats] != record['repeatTrials']
                or any(t['offsetSeconds'] != high or t['pass'] is not True for t in repeats)
                or [t['trial'] for t in probes] != record['directedTrials']
                or [t['offsetSeconds'] for t in probes] != [high-1e-12,low+1e-12]):
            raise ValueError('Reported DFF timing bracket differs from measured trials for '+name)


def verify_output(name, output, *, replay_timing=False):
    evidence = load(output)
    verify(evidence)
    if name == 'leakage':
        verify_leakage_log(evidence)
    if name == 'timing':
        verify_timing_brackets(evidence)
        folder = checked(output).parent
        baselines = {}
        for index, trial in enumerate(evidence['trials']):
            if trial['trial'] != index:
                raise ValueError('Timing trial sequence differs from measured outputs')
            for extension, key in [('cir', 'deckSha256'), ('log', 'logSha256'), ('trace', 'traceSha256')]:
                checked(dict(path=str(folder / f'trial-{index}.{extension}'), sha256=trial[key]))
            if replay_timing:
                group = trial['kind']+'_'+trial['outputDirection']
                trace = folder/f'trial-{index}.trace'
                outcome = measurement._classify_timing(measurement._read_trace(trace),3e-9,
                                                       baselines.get(group),trial['outputDirection'])
                recorded = {key:trial[key] for key in ('pass','reason','clockToQSeconds','limitSeconds') if key in trial}
                if recorded != outcome:
                    raise ValueError(f'Timing trial {index} differs from the simulated Q waveform')
                if group not in baselines:
                    baselines[group] = outcome['clockToQSeconds']
        if replay_timing and baselines != {k:v['baselineClockToQSeconds'] for k,v in evidence['searches'].items()}:
            raise ValueError('Reported clock-to-Q baselines differ from the simulated Q waveforms')


def stage(folder, name, request, execute):
    """Reuse a measured stage only while its request and result files still match."""
    marker = folder / (name + '-stage.json')
    checkpoint = folder / (name + '-awaiting-verification.json')
    if marker.exists():
        record = read(marker)
    elif checkpoint.exists():
        record = read(checkpoint)
    else:
        checked(request)
        active = folder / (name + '-active.json')
        previous = read(active) if active.exists() else None
        filename = 'manifest.json' if name == 'producer' else name + '-evidence.json'
        output = None
        if previous is not None and previous['request'] == request:
            number = previous['attempt']
            if type(number) is not int or number < 1:
                raise ValueError('Invalid characterization attempt number')
            candidate = folder / f'{name}-{number}' / filename
            if candidate.is_file():
                # A reboot can interrupt the final JSON write. Only a complete
                # document can enter the normal waveform and input checks below.
                try:
                    read(candidate)
                except json.JSONDecodeError:
                    pass
                else:
                    output = ref(candidate)
        if output is None:
            attempt = 1
            while (folder / f'{name}-{attempt}').exists():
                attempt += 1
            save(active, dict(request=request, attempt=attempt))
            output = ref(execute(folder / f'{name}-{attempt}'))
        record = dict(request=request, output=output)
        save(checkpoint, record)

    if record['request'] != request:
        raise ValueError(f'{name} measurement belongs to another request')
    checked(request)
    verify_output(name, record['output'], replay_timing=True)
    if not marker.exists():
        checkpoint.replace(marker)
    (folder / (name + '-active.json')).unlink(missing_ok=True)
    return record['output']


def verify_simulator_inputs(request, timing, leakage):
    """Rebuild the simulator inputs without writing into the archived run."""
    with TemporaryDirectory() as scratch:
        work = Path(scratch).resolve()
        for binding, source, filename in ((timing,'netlist','cell.sp'),(leakage,'extractedNetlist','simulation.sp')):
            evidence = load(binding)
            folder = checked(binding).parent
            circuit = checked(evidence['simulationNetlist'])
            expected = measurement._normalized_netlist(checked(request[source]),work/filename)
            if circuit != folder/filename or circuit.read_bytes() != expected.read_bytes():
                raise ValueError('Simulated DFF netlist differs from the requested '+source)
            if source == 'extractedNetlist':
                if (folder/'model.spice').read_text() != measurement._timing_wrapper(request):
                    raise ValueError('DFF leakage model differs from the request')
                decks = [measurement._deck(request, work)[0]]
                if checked(evidence['deck']) != folder/decks[0].name:
                    raise ValueError('DFF leakage deck belongs to a different run')
            else:
                decks = [measurement._write_timing_deck(request,work,t['trial'],t['kind'],
                         t['outputDirection'],t['offsetSeconds']) for t in evidence['trials']]
            for deck in decks:
                # Only the simulator's local include directory differs during replay.
                original = deck.read_text().replace(f'.include "{work}/',f'.include "{folder}/')
                if (folder/deck.name).read_text() != original:
                    raise ValueError('DFF stimulus or included model/netlist differs in '+deck.name)


def measured_receipt(path, point, function, extraction, functional, *, replay_timing=False):
    receipt = read(path)
    req = load(receipt['request'])
    product = load(receipt['producer'])
    source = req['sourceProvenance']
    actual = load(extraction)
    if (receipt['point'] != point or receipt['function'] != function or req['function'] != function
            or source['extraction'] != extraction or source['postLayoutFunction'] != functional
            or source['point'] != point or source['platformManifest'] != actual['modelManifest']
            or req['extractedNetlist'] != actual['netlist'] or req['gds'] != actual['gds']
            or req['timingEvidence'] != receipt['timing'] or req['leakageEvidence'] != receipt['leakage']
            or product['inputRequest'] != receipt['request'] or product['function'] != function):
        raise ValueError('DFF measurement receipt differs from selected sources')
    verify(req)
    verify(product)
    verify_simulator_inputs(req,receipt['timing'],receipt['leakage'])
    for name in ('timing', 'leakage'):
        verify_output(name, receipt[name], replay_timing=replay_timing)
    return ref(path)


def run(campaign,point,function,prepare_only):
    out=access_directory(campaign,point,function)/'characterization'/point
    out.mkdir(parents=True,exist_ok=True)
    with (out/'stage.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        base=setup(campaign,point,function,out)
        if prepare_only: return
        folder=base.parent
        req=read(base)
        def collect(method,filename,target):
            method(req,target)
            return target/filename
        leakage=stage(folder,'leakage',ref(base),lambda t:collect(measurement.measure,'leakage-evidence.json',t))
        timing=stage(folder,'timing',ref(base),lambda t:collect(measurement.measure_timing,'timing-evidence.json',t))
        finish_characterization(out,base,point,function,timing,leakage)


def finish_characterization(out,base,point,function,timing,leakage):
    folder=base.parent
    req=read(base)
    verify_simulator_inputs(req,timing,leakage)
    final=folder/'request.json'
    if not final.exists():
        measurement.finalize(req,checked(leakage),final,checked(timing))
    if read(final)!=dict(req,leakageEvidence=leakage,timingEvidence=timing,timingSource='measured-on-source'):
        raise ValueError('Finalized DFF request differs from its measured inputs')
    def produce(target):
        dff_producer.run(final,target)
        return target/'manifest.json'
    product=stage(folder,'producer',ref(final),produce)
    save(out/'receipt.json',dict(point=point,function=function,request=ref(final),producer=product,leakage=leakage,timing=timing))
    return out/'receipt.json'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('function',choices=('DFF_RESET','DFF_SET'))
    parser.add_argument('--prepare-only',action='store_true')
    args=parser.parse_args()
    run(args.campaign.resolve(),args.point,args.function,args.prepare_only)
