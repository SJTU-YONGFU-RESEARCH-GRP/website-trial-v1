"""Halve the transient step of both selected DFF event benches and compare measured values."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_control_event import analyze_case
from m02_dff_event_windows import verified_entry
from m02_ibex_finish_from_floorplan import checked, save
from sequential_direct_events_v2 import converge_runs, helper_inputs, quiet_baselines
from sequential_event_metrics_v2 import measure
from sequential_latch_capacitance_v1 import trace
from sequential_direct import relative
from sequential_bridge_contract import canonical, power_events


def finer_deck(text, *, step_ps=2.5):
    require(step_ps in (1.25, 2.5), 'Unsupported transient refinement')
    pattern = r'(?m)^tran (\S+) (\S+) 0 (\S+)$'
    matches = re.findall(pattern, text)
    require(len(matches) == 1, 'Expected exactly one transient command')
    first, stop, maximum = matches[0]

    def seconds(value):
        return float(value[:-1])*1e-12 if value.endswith('p') else float(value)
    require(all(math.isclose(seconds(v),5e-12,rel_tol=1e-12) for v in (first,maximum)),
            'Unexpected original transient step')
    return re.sub(pattern, f'tran {step_ps}p {stop} 0 {step_ps}p', text)


def record(path, value):
    if path.exists():
        require(canonical(read(path)) == canonical(value), 'Changed refinement input or result: '+str(path))
    else:
        save(path,value)


def check_baselines(entry, contract, coarse, fine, spec, out):
    """Apply the bridge's full-window input and rail current checks to all four runs."""
    control = contract['control']['role']
    policy = dict(quietCurrentAbsoluteToleranceAmps=1e-12,quietCurrentRelativeTolerance=.05)
    model_file = out/'model-closure.json'
    for model in [spec['modelEntry'],*spec['models']]:
        checked(model)
    record(model_file,dict(entry=spec['modelEntry'],files=spec['models']))
    configuration = out/'event-settings.json'
    record(configuration,dict(pins=spec['pins'],condition=entry['condition'],coordinates=entry['coordinates'],
           stateWindowPolicy=contract['stateWindowPolicy'],baselinePolicy=policy,spinit=spec['spinit']))
    refs = {key:ref(checked(spec[field]))['sha256'] for key,field in
            [('source','netlist'),('gds','gds'),('physicalPv','pvSummary'),
             ('pex','extractedNetlist'),('simulator','ngspice')]}
    refs.update(models=ref(model_file)['sha256'],configuration=ref(configuration)['sha256'])
    # Both archived benches are evaluated by this same adapter. This check alone
    # cannot certify the independent producer identities required for promotion.
    adapter = ref(Path(__file__))
    paths = {'direct':{},'independent':{}}
    results = {}
    for resolution, pair in [('coarse',coarse),('fine',fine)]:
        results[resolution] = {}
        for side, result in pair['results'].items():
            waveform = result['waveform']
            names, rows = trace(waveform)
            columns = dict(zip(names,map(list,zip(*rows))))
            if side == 'independent':
                for role, node in [('d','nd'),('c','nc'),(control.lower(),'nctrl'),('q','q')]:
                    columns['v(sd_'+role+')'] = columns['v('+node+')']
                columns['i(vin_'+control.lower()+')'] = columns['i(vin_ctrl)']
            try:
                baseline = quiet_baselines(columns,contract,entry,entry['plan'],policy)
            except ValueError as exc:
                results[resolution][side] = dict(waveform=waveform,accepted=False,reason=str(exc))
                continue
            artifact = out/(resolution+'-'+side+'-baselines.json')
            record(artifact,baseline)
            results[resolution][side] = dict(waveform=waveform,accepted=True,baseline=ref(artifact))
            run_id = result['deck']['sha256']+'-'+waveform['sha256']
            context,physical = helper_inputs(contract,entry,entry['plan'],columns,baseline,ref(artifact),
                                             waveform,refs,adapter['sha256'],run_id)
            metrics = measure(entry['event'],context,physical)
            step = 5e-12 if resolution=='coarse' else 2.5e-12
            path = out/(resolution+'-'+side+'-metrics.json')
            record(path,dict(adapter=adapter,context=context,metrics=metrics,deck=result['deck'],
                             waveform=waveform,log=result['log'],maximumTimeStepSeconds=step))
            paths[side][resolution] = dict(event=entry['event'],context=context,trace=physical,
                                           metrics=metrics,maximumTimeStepSeconds=step,artifact=ref(path))
    accepted = all(row['accepted'] for runs in results.values() for row in runs.values())
    record(out/'bridge-baselines.json',dict(selection=ref(out/'selection.json'),policy=policy,
           stateWindowPolicy=contract['stateWindowPolicy'],runs=results,accepted=accepted))
    require(accepted,'Bridge quiet-window check failed; see bridge-baselines.json')
    for side, runs in paths.items():
        wrapper = converge_runs(runs['coarse'],runs['fine'])
        record(out/(side+'-bridge-convergence.json'),wrapper)


def acquire(capture, event, out):
    clock = read(capture)
    selected = load(clock['template'])
    inventory = load(selected['fullEventLoadEvidence'])['cells'][selected['master']]
    window = load(inventory['events'][event]['sources']['eventEnergy'])
    request = checked(window['request'])
    coarse_file = checked(window['source'])
    coarse = read(coarse_file)
    require(coarse['event']['id'] == event, 'Different event')
    spec = read(request)
    identity = ('master','cellName','pins','asyncControl','conditions','gds','extractedNetlist',
                'extractionEvidence','models','modelEntry','ngspice','spinit')
    require(all(spec[key] == selected[key] for key in identity),
            'Event source belongs to a different physical cell, simulator or operating condition')
    entry,contract = verified_entry(request,coarse_file.parent,coarse)
    record(out/'selection.json',dict(capture=ref(capture),event=event,source=ref(coarse_file)))
    record(out/'entry.json',entry)
    for side in ('direct','independent'):
        deck = out/(side+'.cir')
        body = finer_deck(checked(coarse['results'][side]['deck']).read_text())
        if deck.exists():
            require(deck.read_text()==body,'Different refined deck')
        else:
            deck.write_text(body)
        work = out/side
        if not work.exists():
            attempt = Path(tempfile.mkdtemp(prefix=side+'-attempt-',dir=out))
            with (attempt/'ngspice.log').open('x') as log:
                subprocess.run([str(checked(spec['ngspice'])),'-b',str(deck)],cwd=attempt,
                               env=dict(os.environ,HOME=str(attempt),OMP_NUM_THREADS='1',
                                        SPICE_SCRIPTS=str(checked(spec['spinit']).parent)),
                               stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
            require((attempt/'waveform.dat').stat().st_size > 0,'Missing refined waveform')
            attempt.rename(work)
        with (work/'waveform.dat').open() as stream:
            require(stream.readline().split()[0].lower()=='time','Missing time column')
            previous = float(stream.readline().split()[0])
            for line in stream:
                now = float(line.split()[0])
                require(0 < now-previous <= 2.5001e-12,'Invalid refined sampling interval')
                previous = now
    fine = analyze_case(entry,out)
    record(out/'fine.json',fine)
    differences = {}
    for side in fine['results']:
        original = coarse['results'][side]
        refined = fine['results'][side]
        require(original['waveform']['sha256'] != refined['waveform']['sha256'],'Reused waveform')
        differences[side] = {}
        for metric in ('effectiveCapacitanceF','deembeddedEnergyJ'):
            a,b = (r['measurement'][metric] for r in (original,refined))
            differences[side][metric] = relative(a,b)
    passed = all(v<=.05 for metrics in differences.values() for v in metrics.values())
    record(out/'convergence.json',dict(selection=ref(out/'selection.json'),fine=ref(out/'fine.json'),
         relativeDifferences=differences,withinFivePercent=passed))
    require(passed,'Coarse and refined measurements differ by more than five percent')
    check_baselines(entry,contract,coarse,fine,spec,out)


def run_event(capture, event, output):
    output.mkdir(parents=True,exist_ok=True)
    with (output/'refinement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        acquire(capture,event,output)


def run_domain(capture, output):
    selected = load(read(capture)['template'])
    measured = load(selected['fullEventLoadEvidence'])['cells'][selected['master']]
    kind = 'rising_'+selected['asyncControl']['kind']+'_dff'
    events = sorted(item['id'] for item in power_events(kind,0))
    require(set(events)==set(measured['events']) and len(events)==36,'Incomplete event domain')
    output.mkdir(parents=True,exist_ok=True)
    with (output/'domain.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        results = {}
        for index, event in enumerate(events):
            folder = output/f'event-{index:02d}'
            run_event(capture,event,folder)
            results[event] = dict(convergence=ref(folder/'convergence.json'),
                                  baselines=ref(folder/'bridge-baselines.json'),
                                  paths={side:ref(folder/(side+'-bridge-convergence.json'))
                                         for side in ('direct','independent')})
        record(output/'domain.json',dict(capture=ref(capture),events=results))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('event',help='An archived event ID, or all to verify the full selected domain')
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    if args.event == 'all':
        run_domain(args.capture.resolve(),args.output.resolve())
    else:
        run_event(args.capture.resolve(),args.event,args.output.resolve())
