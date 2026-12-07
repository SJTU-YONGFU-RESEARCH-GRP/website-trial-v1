"""Run and resume direct, independent and repeated clock-width checks for a web-selected DFF."""
import argparse
import fcntl
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import save
from m02_measure_dff_clock_pulse import measure
from m02_repeat_dff_clock_bounds import repeat
from m02_verify_dff_clock_bounds import verify


def run(release,master,level,folder):
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'workflow.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        delivery=release/'delivery.json'
        if (folder/'screen.json').exists():
            identity=read(folder/'screen.json')['inputs']
            require(identity['qualification']==read(delivery)['qualification'] and identity['master']==master
                    and identity['level']==level,'different screen already occupies this directory')
        summary=folder/'workflow.json'
        job=dict(candidate=read(delivery)['candidate'],delivery=ref(delivery),master=master,level=level)
        if summary.exists():
            old=read(summary)
            require(all(old[k]==v for k,v in job.items()),'output belongs to a different workflow')
        stages=(('direct',lambda:measure(release,master,level,folder),'screen.json'),
                ('independent',lambda:verify(release,folder),'paired-endpoints.json'),
                ('repeats',lambda:repeat(release,folder),'repeated-bounds.json'))
        job['stages']={}
        for name,operation,filename in stages:
            job.update(status='running',stage=name)
            save(summary,job)
            try: operation()
            except Exception as error:
                job.update(status='failed',error=str(error))
                save(summary,job)
                raise
            receipt=folder/filename
            job['stages'][name]=ref(receipt)
            record=read(receipt)
            if name=='independent' and not record['bothPathsBracketed']:
                job.update(status='unresolved',reason='Two independent paths did not verify the same narrow failure/pass bracket.')
                break
            if name=='repeats':
                job.update(status='measured' if record['repeatedStatesAgree'] else 'unresolved',
                           endpointRepeatsAgree=record['repeatedStatesAgree'],endpointsPs=record['endpointsPs'])
        save(summary,job)
        return job


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('master')
    p.add_argument('level',choices=('high','low'))
    p.add_argument('output',type=Path)
    args=p.parse_args()
    print(run(args.release.resolve(),args.master,args.level,args.output.resolve())['status'])
