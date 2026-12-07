"""Acquire and recheck the 20 non-normal power events for a published M02 DFF."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import fcntl
from pathlib import Path
import subprocess
import sys

import sequential_direct_events_v2 as events
from m02_dff_pex_event import read_sources
from m02_verify_dff_pex_events import publication_report
from m02_ibex_finish_from_floorplan import checked, save
from dff_producer import ref, require
from m02_7t_dff_catalog import read


def campaign(publication, root, reuse, measure, normal_coverage=None, only_events=None, workers=2):
    require(workers in (1,2,4),'Choose one, two or four event workers')
    physical=publication_report(publication)
    if normal_coverage:
        normal=read(normal_coverage)
        require(normal['publication']==physical['publication'] and normal['extractedNetlist']==physical['extractedNetlist'],
                'normal coverage belongs to a different publication')
    request=publication/'request.json'
    variant=read(request)['asyncControl']['kind']
    index,ctrl={'set':(0,'S'),'reset':(16,'R')}[variant]
    entry,_=read_sources(index)
    domain=sorted(event['id'] for event,*_ in events.points(entry['contract']).values()
                  if event['input']==ctrl or event['before'][ctrl]==0)
    require(len(domain)==len(set(domain))==20,'unexpected event inventory')
    selected=set(domain if only_events is None else only_events)
    require(selected and selected<=set(domain) and (only_events is None or len(selected)==len(only_events)),
            'unknown or duplicate requested control event')
    identity=dict(request=ref(request),publication=physical['publication'],storedGds=physical['storedGds'],
                  modelNetlist=physical['extractedNetlist'],geometry=physical['geometryEquivalence'])
    checkpoint=root/'coverage.json'
    folders={}
    old_rows={}
    failures={}
    if checkpoint.exists():
        old=read(checkpoint)
        require(old['inputs']==identity,'different source publication')
        for event,row in old['measured'].items():
            folders[event]=checked(row['receipt']).parent
            old_rows[event]=row
        failures.update(old['failures'])
    for path in reuse:
        meta=read(path/'entry.json')
        event=meta['event']['id']
        require(meta['request']==identity['request'] and event in domain,'unmatched event or request')
        require(event not in folders or folders[event]==path,'duplicate event locations')
        folders[event]=path
    require(all(k in domain for k in folders),'unknown recorded event')
    worker=Path(__file__).with_name('m02_dff_control_event.py')
    results={}
    def record():
        save(checkpoint,dict(inputs=identity,domain=domain,measured={e:results[e] for e in domain if e in results},
                             missing=[e for e in domain if e not in results],failures=dict(sorted(failures.items()))))
    def run(event,folder,mode):
        proc=subprocess.run([sys.executable,str(worker),str(request),event,str(folder),mode],
                            capture_output=True,text=True)
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode,proc.args,proc.stdout,proc.stderr)
        receipt=folder/'comparison.json'
        pair=read(receipt)
        require(pair['event']['id']==event and read(checked(pair['entry']))['request']==identity['request'],
                'measurement belongs to another request')
        metric=pair['results']['direct']['measurement']
        row=dict(receipt=ref(receipt),energyJ=metric['deembeddedEnergyJ'],
                 capacitanceF=metric['effectiveCapacitanceF'],relativeDifferences=pair['relativeDifferences'])
        if event in old_rows:
            require(old_rows[event]==row,'existing campaign value changed')
        return row
    for event,folder in folders.items():
        results[event]=run(event,folder,'--replay')
        failures.pop(event,None)
    record()
    if measure:
        pending = {event:root/f'event-{i:02}' for i,event in enumerate(domain)
                   if event in selected and event not in results}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            jobs = {pool.submit(run,event,folder,'--measure'):event for event,folder in pending.items()}
            for job in as_completed(jobs):
                event = jobs[job]
                try:
                    results[event] = job.result()
                    failures.pop(event,None)
                except subprocess.CalledProcessError as err:
                    failures[event] = dict(directory=str(pending[event]),exitCode=err.returncode,
                                           diagnostic=err.stderr or err.stdout)
                record()
    if normal_coverage:
        bridge=Path(__file__).with_name('m02_dff_event_windows.py')
        subprocess.run([sys.executable,str(bridge),str(request),'--coverage',str(normal_coverage),
                        '--coverage',str(checkpoint),'--output',str(root/'bridge-inventory.json')],check=True)
    if measure:
        require(selected<=set(results),'incomplete requested control event measurements')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--reuse',action='append',default=[],type=Path,help='Adopt an existing measured event')
    parser.add_argument('--measure',action='store_true',help='Acquire remaining events')
    parser.add_argument('--normal-coverage',type=Path,help='Combine normal and control measurements for this publication')
    parser.add_argument('--only-event',action='append',help='Measure only the named control event; repeat as needed')
    parser.add_argument('--workers',type=int,choices=(1,2,4),default=2,help='Concurrent independent event directories')
    args=parser.parse_args()
    if args.only_event and not args.measure:
        parser.error('--only-event requires --measure')
    root=args.output.resolve()
    root.mkdir(parents=True,exist_ok=True)
    with (root/'campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        campaign(args.publication.resolve(),root,[p.resolve() for p in args.reuse],args.measure,args.normal_coverage,args.only_event,args.workers)
