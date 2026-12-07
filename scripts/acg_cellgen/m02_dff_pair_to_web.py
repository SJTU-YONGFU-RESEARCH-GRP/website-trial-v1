"""Continue two published DFFs through a selected eight-cell library and web qualification."""
import argparse
import fcntl
import os
import subprocess
import tempfile
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_archive_library_views import selected_release_templates
from m02_compare_dff_data_arcs import verify_candidate
from m02_selected_dff_geometry import verify as verify_selected_geometry
from m02_ibex_finish_from_floorplan import checked, save
from m02_ibex_synthesis_from_export import verify_export
from m02_publish_dff_release import check
from m02_release_measured_libraries import construct, POINTS, run
from m02_web_candidate_from_release import collect, continue_after_bootstrap, dispatch_prepared, resolve_binding, submit


def selected_pair(point, catalog, publications):
    cells = read(catalog/'experimental-catalog.json')['cells']
    scale = {'v095':'0.95','v105':'1.05'}[point.split('-')[1]]
    pair = {}
    for role,pub in zip(('RESET','SET'),publications):
        req = read(pub/'request.json')
        function = 'DFF_'+role
        cell, = [c for c in cells if c['id']==f'ibex_dff_{role.lower()}_{point[1]}t']
        bound = load(cell['config'])['charRuntime']['coordinateTemplates'][scale]
        if (cell['function']!=function or req['function']!=function or req['master']!=cell['master']
                or bound!=ref(pub/'request.json') or req['sourceProvenance']['thresholdVariant']['scale']!=scale):
            raise ValueError('Catalog does not select the supplied '+function+' publication')
        if 'stateDataEvidence' in req:
            import m02_dff_state_producer as producer
            if 'asyncStateEvidence' in req:
                import m02_dff_async_state_producer as producer
            if 'clockStateEvidence' in req:
                import m02_dff_clock_state_producer as producer
            if 'releaseStateEvidence' in req:
                import m02_dff_release_state_producer as producer
            expected_producer = ref(Path(producer.__file__).resolve())
            runtime = load(cell['config'])['charRuntime']
            if runtime['coordinateSequentialProducers'][scale] != expected_producer:
                raise ValueError('Catalog does not bind the selected state producer')
            from m02_verify_paired_width_product import verify_outputs
            verify_outputs(pub/'request.json',pub/'producer',producer=producer.produce)
            manifest = pub/'producer/manifest.json'
            outputs = read(manifest)['outputs']
            if (load(outputs['result'])['producer'] != expected_producer
                    or outputs['liberty'] != ref(pub/'producer/candidate.lib')):
                raise ValueError('State-data publication differs from the rebuilt DFF')
            pair[req['master']] = dict(template=bound,publication=ref(manifest),liberty=outputs['liberty'])
            continue
        verified = load(check(pub,verify_existing=True))
        pair[req['master']] = dict(template=bound,publication=ref(pub/'published-check.json'),
                                    liberty=verified['liberty'])
    return pair


def confirm_export(lib,point,catalog,pair):
    _,_,files=verify_export(lib)
    record=read(lib/'receipt.json')
    if record['coordinate']!=point or record['catalog']!=ref(catalog/'experimental-catalog.json'):
        raise ValueError('Different exported coordinate or catalog')
    actual=selected_release_templates(lib)
    if set(actual)!=set(pair):
        raise ValueError('Different exported DFF pair')
    cells=read(lib/'export/library-manifest.json')['selection']['cells']
    for master,source in pair.items():
        cell,=[c for c in cells if c['masterName']==master]
        if (actual[master][1]!=source['template'] or cell['liberty']['sha256']!=source['liberty']['sha256']):
            raise ValueError('Export used different DFF measurements for '+master)
        request=load(source['template'])
        for level,binding in request.get('clockStateEvidence',{}).items():
            from m02_dff_clock_width_view import probe
            measurement=load(load(binding)['measurement'])
            if measurement['level']!=level or measurement['bracket']['status']!='verified':
                raise ValueError('Missing measured clock boundary for '+master)
            with tempfile.TemporaryDirectory() as tmp:
                probe(request,files['liberty'],level,measurement['bracket']['passPs'],Path(tmp))


def confirm_candidate(web,library,point,settings):
    selected=read(web/'web-qualification.json')
    if (resolve_binding(web,point)!=settings or selected['library']!=ref(library/'receipt.json')
            or load(selected['releaseReadback'])['liberty']!=load(selected['plan'])['branches']['treatment']['liberty']):
        raise ValueError('Different candidate qualification or selected library')
    chain=load(selected['chain'])
    row,=chain['checks']['data']
    items=read(library/'receipt.json')['preparation']['items']
    workflows={i['actualMaster']:i['childWorkflowId'] for i in items}
    expected_ids=set(workflows.values())
    if (len(items)!=len(workflows) or len(expected_ids)!=len(items) or not all(expected_ids)
            or any(i['status']!='complete' for i in items)):
        raise ValueError('Library items lack unique completed workflows')
    for ids in (chain['workflowIds'],chain['view']['data']['workflowIds']):
        if len(ids)!=len(items) or set(ids)!=expected_ids:
            raise ValueError('Candidate workflow list differs from the completed library')
    for category in ('dffReleaseStateReplay','dffClockStateReplay'):
        for master,replay in selected.get(category,{}).items():
            if master not in workflows or replay['workflow']!=workflows[master]:
                raise ValueError('Candidate measurement replay belongs to another workflow')
    expected={(b,c) for b in ('reference','treatment') for c in
              ('selectedInterface','geometryPhysical','measuredCharacterization','sitePdn')}
    checks=row['checks']
    if (row['candidateId']!=selected['candidate'] or row['status']!='checked'
            or row['checks']!=selected['checks']
            or len(checks)!=8 or {(c['branch'],c['capability']) for c in checks}!=expected):
        raise ValueError('Different candidate checks or workflow identities')
    return selected


def recover_web(web,library,point,settings,fixtures):
    """Resume at the dispatch boundary or collect the existing candidate."""
    plan=web/'web-plan'
    log=web/'web-qualification.log'
    if not (plan/'managed-input.json').exists():
        raw = web/'raw'
        if (not web.is_symlink() and web.is_dir() and set(web.iterdir())=={raw}
                and not raw.is_symlink() and (raw/'bootstrap.json').is_file()):
            continue_after_bootstrap(library,fixtures,settings,web,point)
            return
        # The first bootstrap creates only these directories before it verifies assets.
        # Preserve this pre-dispatch attempt, and reject anything unrecognized.
        if web.is_symlink() or not web.is_dir() or any(
                entry.is_symlink() or not entry.is_dir() or entry.relative_to(web).as_posix() not in {'raw','raw/plans'}
                for entry in web.rglob('*')):
            raise ValueError('Unrecognized incomplete web preparation: '+str(web))
        archive=Path(tempfile.mkdtemp(prefix=web.name+'-preparation-',dir=web.parent))
        web.rename(archive/'attempt')
        submit(library,fixtures,settings,web)
        return
    submitted=read(plan/'managed-input.json')
    if (submitted['point']!=point or submitted['receipt']!=ref(library/'receipt.json')
            or checked(submitted['qualificationBinding'])!=settings):
        raise ValueError('Existing web submission uses different inputs')
    if not log.exists():
        dispatch_prepared(library,fixtures,settings,web,point)
        collect(library,web)
        return
    lines=log.read_text().splitlines()
    if not lines or not (Path(lines[0])/'candidate-chain.json').is_file():
        raise ValueError('Web submission has no completed candidate chain: '+str(log))
    chain = read(Path(lines[0])/'candidate-chain.json')
    rows = chain['checks']['data']
    if len(rows)==1 and rows[0]['status']=='failed' and any(
            'm02_async_state_contract.py' in error and any("No module named '"+name+"'" in error for name in ('libcharx','yaml','pydantic')) for error in chain['errors']):
        candidate = chain['view']['data']['id']
        workflows = {item['childWorkflowId'] for item in read(library/'receipt.json')['preparation']['items']}
        if (chain['post']!=200 or chain['coordinate']!=point or set(chain['workflowIds'])!=workflows
                or rows[0]['candidateId']!=candidate):
            raise ValueError('Failed qualification belongs to a different dispatch')
        # Keep the original failed candidate and dispatch this prepared input once after the runtime repair.
        log = web/('runtime-retry-'+ref(log)['sha256']+'.log')
        if not log.exists():
            dispatch_prepared(library,fixtures,settings,web,point,log_file=log)
    stage=Path(tempfile.mkdtemp(prefix='readback-',dir=web))
    for name in ('raw','web-plan'):
        (stage/name).symlink_to((web/name).resolve(),target_is_directory=True)
    collect(library,stage,plan,log)
    confirm_candidate(stage,library,point,settings)
    os.link(stage/'web-qualification.json',web/'web-qualification.json')


def complete_quiet_readback(web, library, selected, pair):
    """Finish a pre-existing qualification receipt from the same submitted candidate."""
    expected={master:load(row['template']) for master,row in pair.items() if 'selectedQuietEvidence' in load(row['template'])}
    if not expected or 'dffSelectedQuiet' in selected:
        return selected
    from m02_web_candidate_from_release import selected_quiet_readback
    assembly=load(read(library/'receipt.json')['preparation']['assembly']['manifest'])
    cells={cell['masterName']:cell for cell in assembly['selection']['cells']}
    chosen=checked(load(selected['plan'])['branches']['treatment']['liberty'])
    report=web/'web-qualification.json'
    original=ref(report)
    results={}
    for master,request in expected.items():
        cell=cells[master]
        comparison=load(cell['evidence']['pathComparison'])
        results[master]=selected_quiet_readback(cell,request,comparison,chosen,web)
        missing=selected['missingTreatmentMeasurements'].get(master)
        if missing is not None:
            if missing['workflow']!=cell['workflowId']:
                raise ValueError('Quiet readback targets a different candidate workflow')
            missing['pairedLeakageReadback']=results[master]
    selected['dffSelectedQuiet']=results
    archive=web/('web-qualification-'+original['sha256']+'.json')
    if not archive.exists():
        os.link(report,archive)
    if ref(archive)['sha256']!=original['sha256'] or ref(report)!=original:
        raise ValueError('Previously collected qualification changed')
    save(report,selected)
    return selected


def finish_coordinate(point,catalog,library):
    receipt_path = library/'receipt.json'
    checkpoint = library/'coordinate-queue.json'
    if not receipt_path.is_file():
        if library.exists() and any(library.iterdir()) and not checkpoint.is_file():
            raise ValueError('Library attempt exists without a receipt: '+str(library))
        library.mkdir(parents=True,exist_ok=True)
        try:
            construct(point,catalog,library)
        except subprocess.CalledProcessError:
            if not receipt_path.is_file() or read(receipt_path)['preparation']['status']=='constructed':
                raise
    receipt = read(receipt_path)
    state = receipt['preparation']['status']
    if state=='constructed':
        return
    if not checkpoint.is_file() or receipt.get('coordinate')!=point or receipt.get('admission'):
        raise ValueError('Unfinished preparation has no matching coordinate queue: '+str(library))
    queue = read(checkpoint)
    if (queue['coordinate']!=point or receipt['databasePath']!=str(Path(queue['work'])/'eda.sqlite')
            or receipt['catalog']!=queue['catalog'] or queue['catalog']!=ref(catalog/'experimental-catalog.json')
            or receipt['recipe']!=queue['recipe'] or queue['recipe']!=ref(catalog/'recipe.json')
            or receipt['preparationManifest']!=queue['manifest']):
        raise ValueError('Unfinished library receipt differs from coordinate queue')
    if receipt.get('observation',{}).get('reason')=='no-stage-progress':
        # A renewed observation may end with the original preparation blocked.
        # Only process a new, settled receipt after reattaching to the same queue.
        prior = ref(receipt_path)
        try:
            construct(point,catalog,library)
        except subprocess.CalledProcessError:
            latest = read(receipt_path)
            if (ref(receipt_path)==prior or latest.get('observation')
                    or latest['preparation']['status']!='blocked'
                    or latest['preparation']['id']!=receipt['preparation']['id']):
                raise
            return finish_coordinate(point,catalog,library)
    elif state=='blocked':
        archived=list(library.glob('blocked-*.json'))
        if archived and [p.name for p in archived]!=['blocked-'+receipt['preparation']['id']+'.json']:
            raise ValueError('Coordinate retry already ended blocked: '+str(receipt_path))
        construct(point,catalog,library,retry_blocked=True)
    else:
        raise ValueError('Cannot export an unfinished library: '+state)
    if read(receipt_path)['preparation']['status']!='constructed':
        raise ValueError('Coordinate preparation has not finished: '+str(receipt_path))


def continue_pair(point,catalog,pubs,fixtures,binding,index,independent,out,library=None,web=None):
    pair=selected_pair(point,catalog,pubs)
    settings=resolve_binding(binding,point)
    library=library or out/'library'
    web=web or out/'web'
    identity=dict(coordinate=point, catalog=ref(catalog/'experimental-catalog.json'),
                  recipe=ref(catalog/'recipe.json'),pair=pair,qualification=ref(settings),
                  dataIndex=ref(index),independent=str(independent),library=str(library),web=str(web))
    out.mkdir(parents=True,exist_ok=True)
    with (out/'release.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        source=out/'inputs.json'
        if source.exists() and read(source)!=identity:
            raise ValueError('This release directory belongs to different inputs')
        save(source,identity)
        finish_coordinate(point,catalog,library)
        if not (library/'export').exists() or not (library/'cell-characterizations').exists() or not (library/'merged-release-check.json').exists():
            run('m02-export-library.mjs',library)
            run('m02_archive_library_views.py',library)
        confirm_export(library,point,catalog,pair)
        qualification=web/'web-qualification.json'
        if not qualification.is_file():
            if web.exists():
                recover_web(web,library,point,settings,fixtures)
            else:
                submit(library,fixtures,settings,web)
        selected=confirm_candidate(web,library,point,settings)
        if not (out/'delivery.json').exists():
            selected=complete_quiet_readback(web,library,selected,pair)
        save(out/'selected-dff-geometry.json',verify_selected_geometry(qualification))
        verify_candidate(qualification,index,independent,out/'independent-data-check.json')
        delivery=out/'delivery.json'
        save(delivery,dict(inputs=ref(source),qualification=ref(qualification),
                    candidate=selected['candidate'],formalChecks=selected['checks'],
                    missing=selected['missingTreatmentMeasurements'],data=ref(out/'independent-data-check.json')))
        return ref(delivery)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point',choices=POINTS)
    for key in ('catalog','reset','set','fixtures','binding','index','independent','output'):
        parser.add_argument(key,type=Path)
    parser.add_argument('--library',type=Path,help='Reuse a previously completed eight-cell export')
    parser.add_argument('--web',type=Path,help='Reuse its completed isolated web candidate')
    parser.add_argument('--verify-async-widths',action='store_true',
                        help='Recheck both measured asynchronous pulse endpoints for each selected DFF')
    args=parser.parse_args()
    paths={k:v.resolve() if isinstance(v,Path) else v for k,v in vars(args).items()}
    continue_pair(paths['point'],paths['catalog'],[paths['reset'],paths['set']],paths['fixtures'],
        paths['binding'],paths['index'],paths['independent'],paths['output'],paths['library'],paths['web'])
    if args.verify_async_widths:
        delivery=read(paths['output']/'delivery.json')
        run('m02_confirm_async_widths.py',checked(delivery['qualification']),paths['output']/'independent-async-widths')
