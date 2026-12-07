"""Collect independently replayed event measurements for one platform-stored DFF."""
from concurrent.futures import ProcessPoolExecutor, as_completed
import argparse
import fcntl
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import ref, require
from m02_7t_dff_catalog import load, read
from m02_ibex_finish_from_floorplan import checked, save
from m02_dff_pex_event import run
from m02_publish_dff_release import check


def publication_report(publication):
    published=load(check(publication,verify_existing=True))
    request_path=publication/'request.json'
    req=read(request_path)
    workflow=load(published['platform'])
    artifacts=[item for stage in workflow['workflow']['stages'] for item in stage['artifacts']]
    model,=[a for a in artifacts if a['role']=='modelVariant']
    require(model['sha256']==req['sourceProvenance']['thresholdVariant']['platformManifest']['sha256'],
            'Stored modelVariant differs from event source')
    gds,=[a for a in artifacts if a['role']=='gds']
    storage=Path(workflow['storageRoot']).resolve(strict=True)
    stored=(storage/gds['relativePath']).resolve(strict=True)
    require(stored.is_relative_to(storage) and ref(stored)['sha256']==gds['sha256'], 'Stored GDS differs')
    source=checked(req['gds'])
    geometry=None
    if gds['sha256']!=req['gds']['sha256']:
        with TemporaryDirectory() as directory:
            audit=Path(directory)/'geometry.json'
            subprocess.run(['klayout','-b','-r',str(Path(__file__).with_name('m02_compare_row_layouts.py')),
                            '-rd','source_gds='+str(source),'-rd','published_gds='+str(stored),
                            '-rd','output='+str(audit)],check=True)
            geometry=read(audit)
        require(geometry['source']==req['gds'] and geometry['published']==ref(stored),
                'Geometry comparison used different layouts')
    extraction=load(req['extractionEvidence'])
    require(extraction['schemaVersion']=='acg.extracted-spice.v1' and extraction['status']=='PASS'
            and extraction['extractionScope']=='parasitic-rc' and extraction['parasiticsIncluded'] is True
            and extraction['gdsSha256']==req['gds']['sha256']
            and extraction['extractedNetlistSha256']==req['extractedNetlist']['sha256']
            and set(extraction['ports'])==set(req['pins'].values()),'Selected GDS/PEX differs')
    first=0 if req['function']=='DFF_SET' else 16
    expected=set(range(first,first+16))
    return dict(master=req['master'],condition=req['conditions'],publication=ref(publication/'published-check.json'),
                platformLiberty=published['liberty'],gds=req['gds'],extractedNetlist=req['extractedNetlist'],
                storedGds=ref(stored),geometryEquivalence=geometry,results={},missingNormalEventIndices=sorted(expected),
                scope='D and CLK transitions with asynchronous control inactive at one load and slew')


def add_event(report, request, folder):
    identity=read(folder/'inputs.json')
    index=identity['index']
    require(type(index) is int and index in report['missingNormalEventIndices']
            and identity['request']==ref(request),'Duplicate or unbound event')
    run(request,index,folder,check_only=True)
    pair=read(folder/'comparison.json')
    q=pair['results']['direct']['measurement']
    report['results'][index]=dict(event=pair['event']['id'],receipt=ref(folder/'comparison.json'),
                                  energyJ=q['deembeddedEnergyJ'],capacitanceF=q['effectiveCapacitanceF'],
                                  relativeDifferences=pair['relativeDifferences'])
    report['missingNormalEventIndices'].remove(index)


def collect(publication, events):
    report=publication_report(publication)
    for folder in events:
        add_event(report,publication/'request.json',folder)
    return report


def acquire(request, output, index):
    folder=output.parent/('event-'+str(index))
    folder.mkdir(exist_ok=True)
    event_report=dict(results={},missingNormalEventIndices=[index])
    with (folder/'event.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(request,index,folder,False)
        add_event(event_report,request,folder)
    return event_report['results'][index]


def campaign(publication, output, folders, indices, workers=2):
    require(workers in (1, 2, 4), "Choose one, two or four event workers")
    folders=list(folders)
    report=publication_report(publication)
    request=publication/'request.json'
    failures={}
    if output.exists():
        old=read(output)
        require(old['publication']==report['publication'],'Coverage output belongs to another publication')
        # Rebuild the coverage from each saved event before carrying it into the next run.
        for row in old['results'].values():
            load(row['receipt'])
            folders.append(Path(row['receipt']['path']).parent)
        failures.update(old.get('failedEvents',{}))
    for folder in dict.fromkeys(folders):
        add_event(report,request,folder)
    def checkpoint():
        report['results']=dict(sorted(report['results'].items()))
        report['failedEvents']={k:failures[k] for k in sorted(failures,key=int)
                                if int(k) in report['missingNormalEventIndices']}
        save(output,report)
    checkpoint()
    pending=[index for index in dict.fromkeys(indices) if index in report['missingNormalEventIndices']]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        submitted={pool.submit(acquire,request,output,index):index for index in pending}
        for future in as_completed(submitted):
            index=submitted[future]
            try:
                report['results'][index]=future.result()
                report['missingNormalEventIndices'].remove(index)
            except (ValueError,OSError,subprocess.SubprocessError) as err:
                failures[str(index)]=dict(error=str(err),directory=str(output.parent/('event-'+str(index))))
            checkpoint()
    if report['failedEvents']:
        raise SystemExit('Unresolved event measurements: '+', '.join(report['failedEvents']))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('event',nargs='*',type=Path)
    parser.add_argument('--power-view',type=Path,help='Read back a normal-operation Liberty once all 16 events pass')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--acquire-index',action='append',type=int,help='Measure the specified inventory event')
    mode.add_argument('--acquire-normal',action='store_true',help='Measure all 16 inactive-control D/CLK events')
    parser.add_argument('--workers',type=int,choices=(1,2,4),default=2,
                        help='Maximum concurrently acquired normal events (default 2)')
    args=parser.parse_args()
    publication=args.publication.resolve()
    folders=[e.resolve() for e in args.event]
    request=publication/'request.json'
    first=0 if read(request)['function']=='DFF_SET' else 16
    indices=list(range(first,first+16)) if args.acquire_normal else args.acquire_index or []
    if len(indices)!=len(set(indices)) or any(i not in range(first,first+16) for i in indices):
        parser.error('Choose distinct indices for the selected DFF')
    if not folders and not indices:
        parser.error('Supply acquired event directories or select events to measure')
    root=args.output.resolve().parent
    root.mkdir(parents=True,exist_ok=True)
    output=args.output.resolve()
    with (root/(output.name+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        campaign(publication,output,folders,indices,args.workers)
        if args.power_view:
            from m02_dff_normal_power_view import build
            build(publication,output,args.power_view.resolve())
    print(output)
