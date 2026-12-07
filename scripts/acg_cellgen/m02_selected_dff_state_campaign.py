"""Plan, measure or replay the selected M02 DFF data constraints across the four coordinates."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import subprocess
from pathlib import Path
from tempfile import NamedTemporaryFile

from m02_7t_dff_catalog import ref
from m02_dff_state_boundaries import audit
from research_admission import read_json

COORDINATES = ('h7-v095','h7-v105','h9-v095','h9-v105')
ARCS = ('setup-rise','setup-fall','hold-rise','hold-fall')


def selected_jobs(release, folder):
    selections=json.loads((release/'selected-web-qualifications.json').read_text())
    independent=json.loads((folder/'qualification-data-setup-hold.json').read_text())
    if set(selections)!=set(COORDINATES):
        raise ValueError('Expected all four Web selections')
    for coordinate in COORDINATES:
        entry=selections[coordinate]
        selection=dict(path=str(release/entry['path']),sha256=entry['sha256'])
        web=read_json(selection)
        views=read_json(web['releaseReadback'])
        if (web['candidate']!=entry['candidate'] or web['coordinate']!=coordinate or views['coordinate']!=coordinate
                or views['liberty']!=read_json(web['plan'])['branches']['treatment']['liberty']):
            raise ValueError('Selected library differs from candidate plan')
        controls=set()
        for master, cell in views['cells'].items():
            if 'template' not in cell:
                continue
            template=read_json(cell['template'])
            if template['function'] not in ('DFF_RESET','DFF_SET'):
                continue
            request_ref=read_json(cell['characterization'])['request']
            request=read_json(request_ref)
            role=request['asyncControl']['kind']
            data=request['extractedDataEvidence']
            if (role in controls or request['cellName']!=master or template['function']!='DFF_'+role.upper()
                    or data!=template['extractedDataEvidence'] or set(data['arcs'])!=set(ARCS)):
                raise ValueError('Selected cell has inconsistent timing inputs')
            controls.add(role)
            receipts=independent[coordinate]['cells'][master]['independent']
            for arc in ARCS:
                yield dict(qualification=selection,coordinate=coordinate,role=role,master=master,
                           arc=arc,request=request_ref,source=data['arcs'][arc],independent=receipts[arc]['receipt'])
        if controls!={'reset','set'}:
            raise ValueError('Expected both selected DFF controls')


def publish(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile('w',dir=path.parent,delete=False) as stream:
        json.dump(data,stream)
        stream.write('\n')
    Path(stream.name).replace(path)


def run(job, output, mode):
    arc=job['arc']
    dest=output/'campaign'/job['qualification']['sha256']/job['master']/(arc+'.json')
    if mode=='plan':
        return dict(job,archived=dest.exists())
    result=audit(read_json(job['request']),{arc:dict(receipt=job['independent'])},output,
                 refine=True,repeat_arc=arc,verify_only=mode=='verify')[arc]
    bracket=result.get('repeatedBracket')
    if bracket is None:
        return dict(job,status='unresolved',first=result['refinedFirstPath'],independentBounds=result['supplementedIndependent'])
    evidence=dict(job,measurement=result)
    if mode=='verify':
        if not dest.exists() or json.loads(dest.read_text())!=json.loads(json.dumps(evidence)):
            raise ValueError('Missing campaign report or report differs from raw trials')
    else:
        publish(dest,evidence)
    return dict(job,status='verified',evidence=ref(dest),distinctRuns=bracket['distinctRuns'],
                failPs=result['refinedFirstPath']['stateFailPs'],passPs=result['refinedFirstPath']['statePassPs'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('--mode',choices=['plan','measure','verify'],default='plan')
    parser.add_argument('--coordinate',choices=COORDINATES)
    parser.add_argument('--role',choices=['set','reset'])
    parser.add_argument('--arc',choices=ARCS)
    parser.add_argument('--workers',choices=range(1,9),default=1,type=int)
    parser.add_argument('--export-libraries', action='store_true',
                        help='Build the three Liberty views for each cell after measuring all four arcs')
    parser.add_argument('--stage-products',action='store_true',
                        help='Publish verified platform products once all four arcs of a cell are available')
    parser.add_argument('--stage-catalog',action='store_true',
                        help='Bind both verified DFF products into the selected coordinate catalog')
    args=parser.parse_args()
    if args.stage_catalog:
        if args.role:
            parser.error('--stage-catalog requires both DFF roles')
        args.stage_products=True
    if args.stage_products and (args.mode!='measure' or args.arc):
        parser.error('--stage-products requires --mode measure and complete four-arc cell selection')
    if args.export_libraries and (args.mode!='measure' or args.arc):
        parser.error('--export-libraries requires --mode measure and complete four-arc cell selection')
    release=args.release.resolve()
    folder=release/'web-selected-event-power-v1'
    jobs=[job for job in selected_jobs(release,folder)
          if all(not getattr(args,k) or getattr(args,k)==job[k] for k in ('coordinate','role','arc'))]
    def execute(job):
        try:
            return run(job,folder/'independent-state-endpoints',args.mode)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            return dict(job,status='error',error=str(exc))
    ok=True
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        if args.export_libraries or args.stage_products:
            from m02_stage_state_products import stage_cell, stage_catalog
            from m02_dff_state_liberty import export
            cells = {}
            failed_arcs = {}
            verified_cells = {}
            futures = {pool.submit(execute,job):job for job in jobs}
            for future in as_completed(futures):
                job = futures[future]
                row = future.result()
                print(json.dumps(row),flush=True)
                ok &= row['status']=='verified'
                key = (job['coordinate'],job['role'])
                if row['status'] != 'verified':
                    failed_arcs.setdefault(key,[]).append(job['arc'])
                group = cells.setdefault(key,[])
                group.append(job)
                if len(group) == len(ARCS):
                    if key in failed_arcs:
                        result = dict(status='pending',failedArcs=sorted(failed_arcs[key]))
                    else:
                        try:
                            group.sort(key=lambda item:ARCS.index(item['arc']))
                            result = stage_cell(folder,group) if args.stage_products else export(group,folder/'independent-state-endpoints')
                        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
                            result = dict(status='error',error=str(exc))
                    print(json.dumps(dict(result,coordinate=key[0],role=key[1])),flush=True)
                    ok &= result['status']==('verified' if args.stage_products else 'exported')
                    if args.stage_catalog and result['status']=='verified':
                        pair = verified_cells.setdefault(key[0],[])
                        pair.append(result)
                        if len(pair)==2:
                            try:
                                catalog = stage_catalog(folder,key[0],pair)
                            except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
                                catalog = dict(status='error',error=str(exc))
                                ok = False
                            print(json.dumps(dict(catalog,coordinate=key[0])),flush=True)
        else:
            for result in pool.map(execute,jobs):
                print(json.dumps(result),flush=True)
                ok &= args.mode=='plan' or result['status']=='verified'
    return 0 if ok else 1


if __name__=='__main__':
    raise SystemExit(main())
