"""Run one 1.25 ps physical diagnostic on a published event rejected at either native step."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import require
from m02_7t_dff_catalog import read, ref, load
from m02_dff_event_refinement import record
from m02_ibex_finish_from_floorplan import checked
from m02_native_dff_event import runtime, replay_measurement
from sequential_latch_capacitance_v1 import trace, window


def signed_integrals(waveform_ref, log_ref, bounds, step):
    names, rows = trace(waveform_ref)
    window(rows, *bounds, step)
    start,end = bounds
    gap = max(b[0]-a[0] for a,b in zip(rows,rows[1:]))
    require(gap <= step*1.00001, 'Waveform exceeds its declared step')
    log = checked(log_ref).read_text()
    require(re.findall(r'(?m)^\s*num_threads\s+(\d+)\s*$',log)==['1'], 'Different native thread count')
    results = {}
    for name in ('vsup','vret','vin_d','vin_c','vin_ctrl'):
        hits = re.findall(r'(?im)^\s*check_'+name+r'\s*=\s*([0-9e.+-]+)',log)
        require(len(hits)==1,'Missing native signed integral '+name)
        native = float(hits[0])
        col = names.index('i('+name+')')
        parts = []
        for a,b in zip(rows,rows[1:]):
            lo,hi = max(a[0],start),min(b[0],end)
            if hi<=lo:
                continue
            def at(t):
                if t==a[0]: return a[col]
                if t==b[0]: return b[col]
                return a[col]+(b[col]-a[col])*(t-a[0])/(b[0]-a[0])
            parts.append((hi-lo)*(at(lo)+at(hi))/2)
        charge = math.fsum(parts)
        ratio = abs(charge-native)/max(abs(charge),abs(native)) if charge or native else 0
        results[name] = dict(nativeChargeC=native,waveformChargeC=charge,relativeDifference=ratio,withinFivePercent=ratio<=.05)
    return dict(trace=waveform_ref,log=log_ref,maximumObservedStepSeconds=gap,integrals=results)


def rejection_inputs(path):
    rejection = read(path)
    if path.name == 'coarse-rejection.json':
        failed = load(rejection['result'])
        require(failed['status']=='ERROR' and failed['error']==rejection['reason']
                ==f"ValueError('native waveform integral mismatch {rejection['source']}')",
                'Different coarse integral rejection')
        return rejection
    from m02_native_event_bridge import fine_charge_check, fine_rejection
    require(path.name=='fine-rejection.json', 'Unexpected rejection receipt')
    parent = path.parent
    pair = read(parent/'native-convergence.json')
    require(pair['fine']==ref(parent/'verification.json'), 'Different original fine verification')
    fine = load(pair['fine'])
    audit = fine_charge_check(fine)
    failed = audit['failedRails']
    require(failed and rejection==fine_rejection(audit), 'Different original fine integral rejection')
    coarse = parent/'coarse-acquisition'
    for key,name in [('coarseResult','result.json'),('coarseDeck','actual.cir'),
                     ('coarseTrace','trace.txt'),('coarseLog','native.log')]:
        require(checked(pair[key])==coarse/name, 'Different original coarse acquisition')
    result = load(pair['coarseResult'])
    require(result['status']=='PASS' and result['traceSha256']==pair['coarseTrace']['sha256']
            and load(fine['result'])['status']=='RAW_ACQUIRED_NOT_QUALIFIED',
            'Different native acquisition status or trace')
    return dict(case=fine['case'],fine=pair['fine'],waveform=pair['coarseTrace'],
                nativeLog=pair['coarseLog'],deck=pair['coarseDeck'],result=pair['coarseResult'],
                source=failed[0],reason=rejection['reason'])


def measure(rejection, output):
    r = rejection_inputs(rejection)
    case_file = checked(r['case'])
    fine = load(r['fine'])
    archived = checked(r['result']).parent
    require(fine['case']==r['case'] and archived==case_file.parent/'coarse-acquisition'
            and checked(r['fine']).parent==case_file.parent
            and all(checked(r[key])==archived/name for key,name in (
            ('waveform','trace.txt'),('nativeLog','native.log'),('deck','actual.cir'))),
            'Different rejected run or waveform')
    capture = load(load(fine['selection'])['capture'])
    spec = load(capture['template'])
    for binding in [spec['extractedNetlist'],spec['modelEntry'],*spec['models']]:
        checked(binding)
    sim = checked(spec['ngspice'])
    startup = checked(spec['spinit'])
    case = read(case_file)
    require(case['startup']==spec['spinit'] and ref(startup)==case['startup'], 'Different simulation startup')
    source = checked(fine['nativeDeck']).read_text()
    trace_name = str(checked(fine['trace']))
    require(source.count('wrdata '+trace_name+' ')==1, 'Missing original trace request')
    body,count = re.subn(r'(?m)^tran 2\.5p (\S+) 0 2\.5p$',r'tran 1.25p \1 0 1.25p',source)
    require(count==1, 'Unexpected fine transient command')
    deck = output/'diagnostic.cir'
    body = body.replace('wrdata '+trace_name+' ','wrdata trace.txt ')
    if deck.exists():
        require(deck.read_text()==body, 'Existing diagnostic deck differs')
    else:
        deck.write_text(body)
    record(output/'input.json',dict(rejection=ref(rejection),source= fine['nativeDeck'],
           simulator=ref(sim),startup=ref(startup),deck=ref(deck),stepSeconds=1.25e-12))
    run = output/'run'
    if not run.exists():
        timeout = 1800 if any(output.glob('attempt-*/native.log')) else 900
        work = Path(tempfile.mkdtemp(prefix='attempt-',dir=output))
        with (work/'native.log').open('x') as log:
            subprocess.run([str(sim),'-b',str(deck)],cwd=work,check=True,timeout=timeout,stdout=log,
                    stderr=subprocess.STDOUT,env=dict(PATH='/usr/bin:/bin',HOME=str(work),OMP_NUM_THREADS='1',
                    SPICE_SCRIPTS=str(startup.parent),NGSPICE_MEAS_PRECISION='17',LC_ALL='C'))
        require((work/'trace.txt').is_file(),'Missing diagnostic trace')
        work.rename(run)
    waveform = ref(run/'trace.txt')
    bounds = case['entry']['plan']['energyInterval']
    comparisons = {}
    for label, waveform_ref, log_ref, step in [
        ('5ps', r['waveform'], r['nativeLog'], 5e-12),
        ('2.5ps', fine['trace'], fine['nativeLog'], 2.5e-12),
        ('1.25ps', waveform, ref(run/'native.log'), 1.25e-12),
    ]:
        comparisons[label] = signed_integrals(waveform_ref,log_ref,bounds,step)
    results = comparisons['1.25ps']['integrals']
    gap = comparisons['1.25ps']['maximumObservedStepSeconds']
    require(len({item['trace']['sha256'] for item in comparisons.values()})==3,'Duplicate physical transient')
    values = replay_measurement(*runtime(),run/'trace.txt',case_file)
    record(output/'diagnostic.json',dict(input=ref(output/'input.json'),scope='additional native transient only',
           eligibleForFlow=False,maximumObservedStepSeconds=gap,trace=waveform,log=ref(run/'native.log'),
           integrals=results,measurement=values,allSignedIntegralsWithinFivePercent=all(
           row['withinFivePercent'] for row in results.values())))
    record(output/'physical-step-comparison.json',dict(diagnostic=ref(output/'diagnostic.json'),
           interval=bounds,steps=comparisons,eligibleForFlow=False))
    print({label:data['integrals'][r['source']] for label,data in comparisons.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rejection',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    with (output/'diagnostic.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        measure(args.rejection.resolve(),output)
