"""Build a selected DFF's three Liberty views after all four repeated data constraints verify."""
import argparse
import fcntl
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import ref
from m02_dff_data_producer import render
from m02_read_dff_data_arcs import parse_arcs, read_arcs
from m02_selected_dff_state_campaign import ARCS, COORDINATES, publish, run, selected_jobs
from research_admission import checked, read_json


def sources(job):
    web = read_json(job['qualification'])
    assembly = read_json(read_json(web['library'])['preparation']['assembly']['manifest'])
    cell, = [item for item in assembly['selection']['cells'] if item['masterName']==job['master']]
    evidence = cell['evidence']
    pair = read_json(evidence['pathComparison'])
    record = read_json(evidence['characterization'])
    if (record['request']!=job['request'] or pair['master']!=job['master']
            or pair['requestSha256']!=job['request']['sha256']
            or pair['selectedLibertySha256']!=cell['liberty']['sha256']):
        raise ValueError('Published cell comparison and selected request differ')
    views = dict(selected=cell['liberty'])
    for side in ('direct','independent'):
        views[side]=evidence[side+'Liberty']
        if views[side]['sha256']!=pair['views'][side]['sha256']:
            raise ValueError('Published path comparison and timing view differ')
    return views


def write_view(request, source, bounds, directory):
    directory.mkdir()
    proof = {arc:dict(failPassBracketPs=bounds[arc]) for arc in ARCS}
    lib = directory/'candidate.lib'
    original = checked(source).read_text()
    lib.write_text(render(original,request,proof))
    data = read_arcs(request,lib,directory)
    if any(abs(data['picoseconds'][arc]-bounds[arc][1])>=.001 for arc in ARCS):
        raise ValueError('OpenSTA signed constraint differs from passing measurement')
    return lib, data


def export(jobs, work):
    master, = {job['master'] for job in jobs}
    selected, = {job['qualification']['sha256'] for job in jobs}
    if {job['arc'] for job in jobs}!=set(ARCS) or len(jobs)!=4:
        raise ValueError('Four selected data arc jobs are required')
    missing=[j['arc'] for j in jobs if not run(j,work,'plan')['archived']]
    if missing:
        return dict(master=master,status='pending',missingArcs=missing)
    receipts = {job['arc']:run(job,work,'verify') for job in jobs}
    if any(row['status']!='verified' for row in receipts.values()):
        raise ValueError('Data endpoints remain unresolved')
    bounds = {arc:[row['failPs'],row['passPs']] for arc,row in receipts.items()}
    first=jobs[0]
    request=read_json(first['request'])
    parent=work/'state-libraries'/selected
    parent.mkdir(parents=True,exist_ok=True)
    target=parent/master
    with (parent/(master+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        with TemporaryDirectory(dir=parent) as tmp:
            stage=Path(tmp)/master
            stage.mkdir()
            views={}
            for side, source in sources(first).items():
                lib, sta = write_view(request,source,bounds,stage/side)
                def saved(path):
                    return dict(ref(path),path=str(target/side/path.name))
                views[side]=dict(source=source,liberty=saved(lib),picoseconds=sta['picoseconds'])
                # The STA log can contain temporary paths. Keep the original log on retries.
                views[side]['log']=saved(checked(sta['log']))
            report=dict(qualification=first['qualification'],request=first['request'],master=master,
                        repeatedMeasurements={k:v['evidence'] for k,v in receipts.items()},boundsPs=bounds,views=views)
            if target.exists():
                previous=json.loads((target/'manifest.json').read_text())
                for side, view in views.items():
                    observed = parse_arcs(request,checked(previous['views'][side]['log']))
                    if observed['picoseconds']!=view['picoseconds']:
                        raise ValueError('Published STA readback differs from rebuilt timing')
                    checked(previous['views'][side]['liberty'])
                    view['log']=previous['views'][side]['log']
                if report!=previous:
                    raise ValueError('Existing library differs from rebuilt measurements')
            else:
                publish(stage/'manifest.json',report)
                stage.rename(target)
    return dict(master=master,status='exported',manifest=ref(target/'manifest.json'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('--coordinate',choices=COORDINATES)
    parser.add_argument('--role',choices=['reset','set'])
    args=parser.parse_args()
    release=args.release.resolve()
    folder=release/'web-selected-event-power-v1'
    cells={}
    for job in selected_jobs(release,folder):
        if (not args.coordinate or job['coordinate']==args.coordinate) and (not args.role or job['role']==args.role):
            cells.setdefault((job['coordinate'],job['role']),[]).append(job)
    complete=True
    for (coordinate,role),jobs in cells.items():
        result=export(jobs,folder/'independent-state-endpoints')
        print(json.dumps(dict(result,coordinate=coordinate,role=role)),flush=True)
        complete &= result['status']=='exported'
    return 0 if complete else 1


if __name__=='__main__':
    raise SystemExit(main())
