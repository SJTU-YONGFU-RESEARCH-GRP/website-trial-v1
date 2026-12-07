"""Replay the M02 in-pulse and retained-state windows on the selected asynchronous sweep."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import math
import fcntl
import os
import subprocess
from tempfile import mkdtemp
from pathlib import Path

from m02_7t_dff_catalog import load, ref, save
from m02_dff_pex_event import read_sources
from m02_measure_async_pulse import stimulus
from m02_selected_dff_state_campaign import selected_jobs
from research_admission import checked
from sequential_bridge_contract import _windows, expected_metrics
from sequential_latch_capacitance_v1 import window


def inspect_trial(request, metric, width, trial, load_ff, path='direct'):
    generator = stimulus
    if path=='independent':
        from m02_confirm_async_widths import bench
        generator = bench
    elif path!='direct':
        raise ValueError('Unknown measurement path')
    if checked(trial['deck']).read_text() != generator(request,width,load_ff):
        raise ValueError('Unexpected control bench, load or width')
    policy = metric['windowPolicy']
    duration = policy['minimumDurationSeconds']
    control = metric['arc']['related']
    # The retained acquisition centers each 20 ps input ramp at the requested edge.
    start = 6e-9
    end = start + width*1e-12
    phase_end = end - 10e-12
    def interval(stop):
        return math.nextafter(stop-duration,-math.inf),stop
    if interval(phase_end)[0] <= start+10e-12:
        return dict(status='inconclusive',reason='active window does not fit between settled input edges')
    rows = [list(map(float,row.split())) for row in checked(trial['waveform']).read_text().splitlines()]
    if not rows or any(len(row)!=5 or not all(map(math.isfinite,row)) for row in rows):
        raise ValueError('Invalid asynchronous pulse waveform')
    from dff_producer import crossings
    for column,rise,expected in [(2,True,[2000,12000]),(2,False,[4000]),
                                 (3,True,[1000,6000+width]),(3,False,[6000])]:
        measured = [t*1e12 for t in crossings(rows,column,0.9,rise)]
        if len(measured)!=len(expected) or any(abs(a-b)>.02 for a,b in zip(measured,expected)):
            raise ValueError('Incorrect clock, control transition or pulse width')
    phase, = metric['observationPhases']
    results = {}
    for name,state,stop in [('before',metric['before'],start-20e-12),
                            (phase['id'],phase['state'],phase_end),
                            ('after',metric['after'],11.95e-9)]:
        low,high = interval(stop)
        samples = window(rows,low,high,policy['maximumSampleGapSeconds'])
        levels = {}
        for column,pin in enumerate(('Q','C',control,'D'),1):
            level = state[pin]
            trace = dict(expectedLevel=level,startSeconds=low,endSeconds=high,
                         maxSampleGapSeconds=policy['maximumSampleGapSeconds'],
                         samples=[[row[0],row[column]] for row in samples])
            levels[pin] = _windows({pin:trace},{pin:level},metric['condition'],policy)
        results[name] = dict(startSeconds=low,endSeconds=high,levels=levels)
    if not all(results['before']['levels'].values()) or not all(
            value for row in results.values() for pin,value in row['levels'].items() if pin!='Q'):
        status = 'inconclusive'
    else:
        status = 'pass' if all(row['levels']['Q'] for row in results.values()) else 'fail'
    return dict(status=status,windows=results,waveform=trial['waveform'])


def probe(request,metric,width,path,load_ff,output,verify_only=False):
    from m02_confirm_async_widths import bench
    if not 1020 < width <= 4000:
        raise ValueError('Probe must fit the active and retained observation windows')
    receipt = output/'trial.json'
    if verify_only and not receipt.is_file():
        raise FileNotFoundError(receipt)
    output.mkdir(parents=True,exist_ok=True)
    with (output/'trial.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if receipt.exists():
            from m02_7t_dff_catalog import read
            trial = read(receipt)
        else:
            work = Path(mkdtemp(prefix='attempt-',dir=output))
            net = work/'test.cir'
            net.write_text((stimulus if path=='direct' else bench)(request,width,load_ff))
            log = work/'ngspice.log'
            with log.open('w') as stream:
                subprocess.run([str(checked(request['ngspice'])),'-b',net.name],cwd=work,check=True,
                               timeout=120,stdout=stream,stderr=subprocess.STDOUT,
                               env=dict(os.environ,HOME=str(work),SPICE_SCRIPTS=str(checked(request['spinit']).parent),
                                        OMP_NUM_THREADS='1'))
            trial = dict(deck=ref(net),log=ref(log),waveform=ref(work/'waveform.dat'))
        net = checked(trial['deck']).resolve()
        attempt = net.parent
        if (attempt.parent != output.resolve() or not attempt.name.startswith('attempt-')
                or net.name != 'test.cir' or checked(trial['log']).resolve() != attempt/'ngspice.log'
                or checked(trial['waveform']).resolve() != attempt/'waveform.dat'):
            raise ValueError('Pulse trial artifacts belong to another acquisition')
        result = inspect_trial(request,metric,width,trial,load_ff,path)
        if not receipt.exists():
            save(receipt,trial)
        return dict(trial=ref(receipt),**result)


def refine(probes, acquire, policy):
    resolution = round(policy['resolutionSeconds']*1e12)
    paths = ('direct','independent')
    def verdict(sample):
        values = {sample[path]['status'] for path in paths}
        return values.pop() if len(values)==1 else 'disagreement'
    while True:
        for width,sample in probes.items():
            if verdict(sample) not in ('pass','fail'):
                return dict(status='unresolved',widthPs=width,reason=verdict(sample))
        failures = [width for width,sample in probes.items() if verdict(sample)=='fail']
        passes = [width for width,sample in probes.items() if verdict(sample)=='pass']
        if not failures or not passes:
            return dict(status='unbracketed')
        lo,hi = max(failures),min(passes)
        if lo>=hi:
            return dict(status='nonmonotone',failPs=lo,passPs=hi)
        if hi-lo<=resolution:
            break
        mid = (lo+hi)//2
        if mid in probes:
            return dict(status='unresolved',widthPs=mid,reason=verdict(probes[mid]))
        probes[mid] = acquire(mid,0)
    repeats = {}
    runs = set()
    for width,status in ((lo,'fail'),(hi,'pass')):
        observations = [probes[width],*(acquire(width,i) for i in range(1,policy['repeats']))]
        repeats[width] = observations
        for sample in observations:
            if verdict(sample)!=status:
                return dict(status='unresolved',widthPs=width,reason='endpoint repeat differs',repeats=repeats)
            for path in paths:
                run = checked(load(sample[path]['trial'])['deck']).parent.resolve()
                if run in runs:
                    raise ValueError('Reused asynchronous endpoint acquisition')
                runs.add(run)
    return dict(status='verified',failPs=lo,passPs=hi,distinctRuns=len(runs),repeats=repeats)


def audit(request, *, widths=(), output=None, refine_bounds=False, verify_only=False):
    from m02_verify_async_pulse import verify_sweep
    binding = request['extractedPulseEvidence']
    sweep = load(binding)
    parent = load(sweep['request'])
    if any(request.get(k)!=v for k,v in parent.items()):
        raise ValueError('Control sweep belongs to a different request')
    published = verify_sweep(parent,binding)
    role = request['asyncControl']['kind']
    source,_ = read_sources({'reset':16,'set':0}[role])
    identity = 'pulse_'+{'reset':'R','set':'S'}[role]+'_active'
    metric, = [m for m in expected_metrics(source['contract']).values() if m['identity']==identity]
    if metric['condition']!=dict(request['conditions'],vssV=0):
        raise ValueError('Different operating condition')
    states = {w:inspect_trial(request,metric,int(w),trial,published['loadFf'])
              for w,trial in sweep['trials'].items() if int(w)>0}
    with ThreadPoolExecutor(max_workers=2) as executor:
        def acquire(width,repeat):
            folder = output/str(width)
            if repeat:
                folder = folder/('repeat-'+str(repeat))
            futures = {path:executor.submit(probe,request,metric,width,path,published['loadFf'],folder/path,verify_only)
                       for path in ('direct','independent')}
            return {path:future.result() for path,future in futures.items()}
        probes = {width:acquire(width,0) for width in widths}
        bracket = refine(probes,acquire,metric['bracketPolicy']) if refine_bounds else None
    return dict(source=binding,published=published,metric=identity,trials=states,probes=probes,
                **({'stateBracket':bracket} if refine_bounds else {}))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--coordinate',choices=('h7-v095','h7-v105','h9-v095','h9-v105'))
    parser.add_argument('--role',choices=('reset','set'))
    parser.add_argument('--probe-width',action='append',type=int,default=[])
    parser.add_argument('--refine',action='store_true',help='Refine confirmed fail/pass probe widths and repeat both endpoints')
    parser.add_argument('--verify-only',action='store_true',help='Rebuild the result from saved acquisitions and reject missing or misplaced waveforms')
    args = parser.parse_args()
    if args.refine and len(set(args.probe_width))<2:
        parser.error('--refine requires at least two different probe widths')
    release = args.release.resolve()
    results = []
    for job in selected_jobs(release,release/'web-selected-event-power-v1'):
        if job['arc']=='setup-rise' and (not args.coordinate or job['coordinate']==args.coordinate) and (not args.role or job['role']==args.role):
            row = audit(load(job['request']),widths=args.probe_width,refine_bounds=args.refine,verify_only=args.verify_only,
                        output=args.output.resolve().parent/'pulse-probes'/job['request']['sha256'])
            results.append(dict(qualification=job['qualification'],request=job['request'],
                                coordinate=job['coordinate'],role=job['role'],**row))
            print(job['coordinate'],job['role'],{k:v['status'] for k,v in row['trials'].items()},flush=True)
    save(args.output,dict(protocol=ref(Path(__file__)),cells=results))
