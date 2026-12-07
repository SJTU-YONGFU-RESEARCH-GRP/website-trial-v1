"""Measure relaxed clock-to-Q delay and slew using the two validated data fixtures."""
import argparse
import fcntl
import os
from pathlib import Path
import subprocess

from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_data_crosscheck import classify, direct_deck
from m02_extend_dff_data_baseline import retime
from m02_ibex_finish_from_floorplan import checked
from m02_release_data_constraints import decode_sample, replay


def capture(folder, body, name, req, check_only):
    folder.mkdir(exist_ok=True)
    deck, wave, log = folder/name, folder/'waveform.dat', folder/'ngspice.log'
    receipt = folder/'capture.json'
    if not receipt.exists():
        if check_only:
            raise ValueError('Missing completed capture at '+str(folder))
        deck.write_text(body)
        with log.open('w') as stream:
            subprocess.run([checked(req['ngspice']),'-b',deck.name],cwd=folder,check=True,timeout=210,
                           env=dict(os.environ,HOME=str(folder),SPICE_SCRIPTS=str(checked(req['spinit']).parent),
                                    OMP_NUM_THREADS='1'),stdout=stream,stderr=subprocess.STDOUT)
        save(receipt,dict(deck=ref(deck),waveform=ref(wave),log=ref(log)))
    if deck.read_text()!=body or read(receipt)!=dict(deck=ref(deck),waveform=ref(wave),log=ref(log)):
        raise ValueError('Clock capture changed')
    return wave


def measure(index, arc, out, check_only=False, direct_probe=None):
    cell,kind,direction = arc.split('-')
    snapshot = read(index)
    binding = snapshot['cells'][cell]['request']
    req = load(binding)
    if (req['conditions'].get('temperatureC'), req['conditions'].get('vddV'), req['conditions'].get('corner')) != (25,1.8,'tt'):
        raise ValueError('The direct DFF clock fixture requires 25 C, 1.8 V and TT')
    record = snapshot['arcs'][arc]
    source = checked(record['result'])
    if record['status']!='bracketed' or replay(source.parent,binding,kind,direction)!=record:
        raise ValueError('Expected an independently reproducible data acquisition')
    raw = read(source)
    # Extended searches retain the 1500 ps stimulus in the bound original acquisition.
    original = load(raw['relaxedSource']) if 'relaxedSource' in raw else raw
    template = checked(original['trials']['1500']['deck']).read_text()
    rising = direction=='rise'
    up = rising if kind=='setup' else not rising
    out.mkdir(parents=True,exist_ok=True)
    rows = {}
    with (out/'clock.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for offset in (1800,2300):
            for fixture in ('direct','libchar'):
                folder = out/(fixture+'-'+str(offset))
                if fixture=='direct':
                    body = direct_deck(req,kind,rising,offset)
                    if direct_probe:
                        prior = read(direct_probe)
                        if prior['arc']!=arc or prior['source']!=record['result'] or prior['request']!=binding:
                            raise ValueError('Direct clock probe source differs')
                        sample = prior['direct'][str(offset)]
                        if checked(sample['deck']).read_text()!=body:
                            raise ValueError('Direct clock stimulus differs')
                        checked(sample['log'])
                        wave = checked(sample['waveform'])
                    else:
                        wave = capture(folder,body,'direct.cir',req,check_only)
                    delay = classify(wave,kind,rising,offset)
                    start = 9.5e-9
                else:
                    wave = capture(folder,retime(template,req['pins']['D'],kind,offset),'test.cir',req,check_only)
                    seconds = decode_sample(folder,req,offset,kind,rising)
                    delay = None if seconds is None else seconds*1e12
                    start = 7.6e-9
                if delay is None:
                    raise ValueError('Expected captured clock transition')
                data = [list(map(float,row.split())) for row in wave.read_text().splitlines()]
                data = [row for row in data if row[0]>=start]
                times = []
                for fraction in ([.2,.5,.8] if up else [.8,.5,.2]):
                    threshold = fraction*req['conditions']['vddV']
                    time, = crossings(data,1,threshold,up)
                    if crossings(data,1,threshold,not up):
                        raise ValueError('Multiple output transitions')
                    times.append(time)
                clock, = crossings(data,2,req['conditions']['vddV']/2,True)
                if not clock<=times[0]<times[1]<times[2] or abs((times[1]-clock)*1e12-delay)>.15:
                    raise ValueError('Clock reference differs')
                rows[fixture+'-'+str(offset)] = dict(waveform=ref(wave),delayPs=delay,slewPs=(times[2]-times[0])*1e12)
        spread = {key:max(r[key] for r in rows.values())-min(r[key] for r in rows.values())
                  for key in ('delayPs','slewPs')}
        result = dict(arc=arc,source=record['result'],request=binding,observations=rows,spreadPs=spread,
                      stable=all(v<=5 for v in spread.values()))
        target = out/'clock.json'
        if target.exists() and read(target)!=result:
            raise ValueError('Recorded clock evidence differs')
        if not target.exists():
            if check_only: raise ValueError('Missing clock result')
            save(target,result)
        return result


def measure_cell(index, cell, out, check_only=False, probe_root=None):
    summaries = {}
    for edge, arcs in [('rise',('setup-rise','hold-fall')), ('fall',('setup-fall','hold-rise'))]:
        samples = {}
        for suffix in arcs:
            arc = cell+'-'+suffix
            folder = out/arc
            prior = probe_root/arc/'baseline.json' if probe_root else None
            if prior and not prior.exists():
                prior = None
            measurement = measure(index,arc,folder,check_only,prior)
            samples.update({arc+'/'+path:row for path,row in measurement['observations'].items()})
        spread = {key:max(row[key] for row in samples.values())-min(row[key] for row in samples.values())
                  for key in ('delayPs','slewPs')}
        baseline = samples[cell+'-'+arcs[0]+'/libchar-2300']
        summaries[edge] = dict(observations=samples,spreadPs=spread,stable=all(v<=5 for v in spread.values()),
                               measuredDelayPs=baseline['delayPs'],measuredSlewPs=baseline['slewPs'])
    result = dict(dataIndex=ref(index),cell=cell,request=read(index)['cells'][cell]['request'],arcs=summaries,
                  directProbeDirectory=str(probe_root) if probe_root else None,
                  stable=all(summary['stable'] for summary in summaries.values()))
    target = out/'paired-clock.json'
    if target.exists():
        if read(target)!=result: raise ValueError('Combined clock evidence differs')
    elif not check_only:
        save(target,result)
    else:
        raise ValueError('Missing combined clock evidence')
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('index',type=Path)
    p.add_argument('arc')
    p.add_argument('out',type=Path)
    p.add_argument('--direct-probe',type=Path)
    p.add_argument('--check-only',action='store_true')
    p.add_argument('--direct-probe-directory',type=Path,help='Reuse completed direct probes when measuring an entire cell')
    args=p.parse_args()
    if args.arc in ('reset','set'):
        if args.direct_probe: p.error('Use --direct-probe-directory for a cell')
        result=measure_cell(args.index.resolve(),args.arc,args.out.resolve(),args.check_only,
                            args.direct_probe_directory.resolve() if args.direct_probe_directory else None)
        print({edge:row['spreadPs'] for edge,row in result['arcs'].items()},flush=True)
        raise SystemExit(0 if result['stable'] else 1)
    if args.direct_probe_directory: p.error('--direct-probe-directory requires an entire cell')
    result=measure(args.index.resolve(),args.arc,args.out.resolve(),args.check_only,args.direct_probe)
    print(result['arc'],result['spreadPs'],result['stable'])
    raise SystemExit(0 if result['stable'] else 1)
