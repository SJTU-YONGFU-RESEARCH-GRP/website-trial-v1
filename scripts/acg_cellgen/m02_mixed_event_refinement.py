"""Complete a published 5 ps direct / 2.5 ps independent pair on both measurement grids."""
import fcntl
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_control_event import analyze_case
from m02_dff_event_refinement import check_baselines, finer_deck, record, acquire as standard_measurement
from m02_dff_event_windows import verified_entry
from m02_ibex_finish_from_floorplan import checked
from sequential_direct import relative


def coarse_independent_deck(text):
    coarse,count=re.subn(r'(?m)^tran 2\.5p (\S+) 0 2\.5p$',r'tran 5p \1 0 5p',text)
    return coarse if count==1 and finer_deck(coarse)==text else None


def bind(path,source):
    original=checked(source)
    if not path.exists():
        path.symlink_to(original)
    require(path.resolve(strict=True)==original.resolve(strict=True),'Changed archived input: '+str(path))


def acquire_side(folder,side,body,spec,acquire):
    deck=folder/(side+'.cir')
    if deck.exists():
        require(deck.read_text()==body,'Existing event deck differs')
    else:
        deck.write_text(body)
    dest=folder/side
    if not dest.exists():
        require(acquire,'Missing archived simulation: '+str(dest))
        timeout = 1200 if any(folder.glob(side+'-attempt-*')) else 600
        attempt=Path(tempfile.mkdtemp(prefix=side+'-attempt-',dir=folder))
        with (attempt/'ngspice.log').open('x') as log:
            subprocess.run([str(checked(spec['ngspice'])),'-b',str(deck)],cwd=attempt,
                           env=dict(os.environ,HOME=str(attempt),SPICE_SCRIPTS=str(checked(spec['spinit']).parent),
                                    OMP_NUM_THREADS='1'),stdout=log,stderr=subprocess.STDOUT,timeout=timeout,check=True)
        require((attempt/'waveform.dat').stat().st_size>0,'Missing event waveform')
        attempt.rename(dest)


def mixed_event(capture,event,out,window,archived,coarse_text,acquire):
    spec=load(window['request'])
    template=load(read(capture)['template'])
    keys=('master','cellName','pins','asyncControl','conditions','gds','extractedNetlist','extractionEvidence',
          'models','modelEntry','ngspice','spinit')
    require(all(spec[k]==template[k] for k in keys) and archived['event']['id']==event,'Different published event')
    entry,contract=verified_entry(checked(window['request']),checked(window['source']).parent,archived)
    record(out/'selection.json',dict(capture=ref(capture),event=event,source=window['source']))
    record(out/'entry.json',entry)
    coarse=out/'mixed-coarse'
    coarse.mkdir(exist_ok=True)
    record(coarse/'entry.json',entry)
    for folder,side in ((coarse,'direct'),(out,'independent')):
        original=archived['results'][side]
        (folder/side).mkdir(exist_ok=True)
        for key,name in [('waveform','waveform.dat'),('log','ngspice.log')]:
            bind(folder/side/name,original[key])
        bind(folder/(side+'.cir'),original['deck'])
    acquire_side(out,'direct',finer_deck(checked(archived['results']['direct']['deck']).read_text()),spec,acquire)
    acquire_side(coarse,'independent',coarse_text,spec,acquire)
    pairs=[]
    for folder,step in ((coarse,5e-12),(out,2.5e-12)):
        pair=analyze_case(entry,folder)
        for side,r in pair['results'].items():
            with checked(r['waveform']).open() as stream:
                next(stream)
                previous=float(next(stream).split()[0])
                for line in stream:
                    now=float(line.split()[0])
                    require(0<now-previous<=step*1.00001,'Waveform exceeds declared step')
                    previous=now
        pairs.append(pair)
    coarse_pair,fine=pairs
    record(coarse/'comparison.json',coarse_pair)
    record(out/'fine.json',fine)
    differences={}
    for side in ('direct','independent'):
        a,b=(p['results'][side] for p in pairs)
        require(a['waveform']['sha256']!=b['waveform']['sha256'],'Reused resolution waveform')
        differences[side]={k:relative(a['measurement'][k],b['measurement'][k])
                           for k in ('effectiveCapacitanceF','deembeddedEnergyJ')}
    passed=all(v<=.05 for d in differences.values() for v in d.values())
    record(out/'convergence.json',dict(selection=ref(out/'selection.json'),fine=ref(out/'fine.json'),
           coarse=ref(coarse/'comparison.json'),relativeDifferences=differences,withinFivePercent=passed))
    require(passed,'Mixed-source measurements failed step convergence')
    check_baselines(entry,contract,coarse_pair,fine,spec,out)


def run_event(capture,event,out,acquire=True):
    template=load(read(capture)['template'])
    inv=load(template['fullEventLoadEvidence'])['cells'][template['master']]
    window=load(inv['events'][event]['sources']['eventEnergy'])
    archived=load(window['source'])
    text=checked(archived['results']['independent']['deck']).read_text()
    coarse=coarse_independent_deck(text)
    out.mkdir(parents=True,exist_ok=True)
    with (out/'refinement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if coarse is None:
            if not acquire:
                for side in ('direct','independent'):
                    require((out/side/'waveform.dat').is_file() and (out/side/'ngspice.log').is_file(),
                            'Missing archived simulation: '+str(out/side))
            else:
                for side in ('direct','independent'):
                    if (out/side).exists() or not any(out.glob(side+'-attempt-*')):
                        continue
                    require(read(out/'selection.json')==dict(capture=ref(capture),event=event,source=window['source']),
                            'Interrupted simulation belongs to another event')
                    body=finer_deck(checked(archived['results'][side]['deck']).read_text())
                    acquire_side(out,side,body,load(window['request']),True)
            return standard_measurement(capture,event,out)
        mixed_event(capture,event,out,window,archived,coarse,acquire)


def run_domain(capture,output):
    from sequential_bridge_contract import power_events
    template=load(read(capture)['template'])
    inventory=load(template['fullEventLoadEvidence'])['cells'][template['master']]
    expected={e['id'] for e in power_events('rising_'+template['asyncControl']['kind']+'_dff',0)}
    require(set(inventory['events'])==expected and len(expected)==36,'Incomplete event domain')
    output.mkdir(parents=True,exist_ok=True)
    with (output/'domain.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        results={}
        for index,event in enumerate(sorted(expected)):
            folder=output/f'event-{index:02d}'
            run_event(capture,event,folder)
            results[event]=dict(convergence=ref(folder/'convergence.json'),baselines=ref(folder/'bridge-baselines.json'),
                                paths={s:ref(folder/(s+'-bridge-convergence.json')) for s in ('direct','independent')})
        record(output/'domain.json',dict(capture=ref(capture),events=results))
