"""Build and measure both DFF requests for one exact point from the library DOE preflight."""
import argparse
from contextlib import redirect_stdout
import fcntl
import hashlib
from decimal import Decimal
import json
import subprocess
import sys
from pathlib import Path

import dff_producer
import dff_producer_request as measurement
import model_variant
from m02_bind_coordinate_templates import publish
from m02_dff_variant_request import prepare
from m02_platform_environment import platform_env


def read(binding):
    measurement.verify(binding)
    return json.loads(Path(binding['path']).read_bytes())


def stage_directory(folder, name, receipt):
    """Keep incomplete simulations intact and replay only their unfinished stage."""
    target=folder/name
    index=1
    while target.exists() and not (target/receipt).is_file():
        index+=1
        target=folder/f'{name}-attempt-{index}'
    return target


def measured_cell(folder, base, manifest, scale, *, prepare_only=False):
    prepare(Path(base['path']),manifest,measurement.sha(manifest),Decimal(scale),folder,resume=True)
    if prepare_only:
        return measurement.ref(folder/'request.base.json')
    request=json.loads((folder/'request.base.json').read_bytes())
    stages={}
    for name,method in [('leakage',measurement.measure),('timing',measurement.measure_timing)]:
        filename=name+'-evidence.json'
        stage=stage_directory(folder,name,filename)
        evidence=stage/filename
        if not evidence.is_file():
            method(request,stage)
        stages[name+'Evidence']=measurement.ref(evidence)
    timing=read(stages['timingEvidence'])
    model_files={m['path']:m['sha256'] for m in request['models']}
    fingerprint=hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if timing['modelFiles']!=model_files or timing['requestSha256']!=fingerprint:
        raise ValueError('Timing acquisition belongs to another request or threshold')
    final=folder/'request.json'
    expected={**request,**stages}
    if final.is_file():
        if read(measurement.ref(final))!=expected:
            raise ValueError('Stored final request differs from measurement checkpoints')
    else:
        pending=folder/'request.pending.json'
        # finalize requires a fresh path. Preserve a partially written finalization.
        index=1
        while pending.exists():
            index+=1
            pending=folder/f'request.pending-{index}.json'
        measurement.finalize(request,stages['leakageEvidence']['path'],pending,stages['timingEvidence']['path'])
        pending.replace(final)
    context=dff_producer.validate(expected,final)
    producer=stage_directory(folder,'producer','manifest.json')
    if not producer.is_dir():
        dff_producer.run(final,producer)
    manifest_ref=measurement.ref(producer/'manifest.json')
    product=read(manifest_ref)
    measurement.verify(product)
    result=read(product['outputs']['result'])
    request_ref=measurement.ref(final)
    if (product['inputRequest']!=request_ref or result['request']!=request_ref or not result['accepted']
            or product['producer']!=measurement.ref(dff_producer.__file__)
            or product['outputs']['liberty']!=measurement.ref(producer/'candidate.lib')
            or (producer/'candidate.lib').read_text()!=dff_producer.liberty(context)):
        raise ValueError('Stored producer output differs from validated cell')
    return dict(request=request_ref,producer=manifest_ref)


def producer_view(folder,record):
    final=folder/'request.json'
    producer=Path(record['producer']['path']).parent
    if record['request']!=measurement.ref(final) or producer.parent!=folder or record['producer']!=measurement.ref(producer/'manifest.json'):
        raise ValueError('Cell checkpoint outside selected measurement')
    if producer==folder/'producer':
        return folder
    view=folder/('dispatch-'+producer.name)
    view.mkdir(exist_ok=True)
    for name,target in [('request.json',final),('producer',producer)]:
        path=view/name
        if not path.exists():
            path.symlink_to(target)
        if path.resolve()!=target:
            raise ValueError('Stale measurement publication view')
    return view


def supports_geometry(variables):
    return (variables['cell_height_tracks'] in (7, 9)
            and variables['tx_arrangement']=='fold' and variables['pin_access_count']==1
            and variables['pin_offset_phase']==0)


def sample(report, point_id, out, *, prepare_only=False):
    campaign = json.loads(report.read_bytes())
    point, = [p for p in campaign['points'] if p['pointId'] == point_id]
    v = point['variables']
    if not supports_geometry(v):
        raise ValueError('Selected geometry requires a different physical source')
    scale = str(v['vth0Scale'])
    catalog = read(campaign['catalog'])
    entries = [c for c in catalog['cells'] if c['height'] == v['cell_height_tracks'] and c['charCategory'] == 'sequential']
    if sorted(c['function'] for c in entries) != ['DFF_RESET', 'DFF_SET']:
        raise ValueError('Expected both sequential cells')
    from m02_ibex_finish_from_floorplan import save
    out.mkdir(exist_ok=True)
    identity=dict(point=point_id,variables=v,catalog=campaign['catalog'],design=measurement.ref(report))
    marker=out/'sample-inputs.json'
    if marker.is_file():
        if json.loads(marker.read_bytes())!=identity:
            raise ValueError('Existing sample belongs to a different DOE point')
    elif not list(out.iterdir()):
        save(marker,identity)
    else:
        # Pre-checkpoint directories can be identified by their original manifest.
        previous=out/'model/variant-manifest.json'
        if not previous.is_file() or str(json.loads(previous.read_bytes())['scale'])!=scale:
            raise ValueError('Existing unmarked sample lacks the selected threshold')
    manifest = out/'model'/'variant-manifest.json'
    outputs = {}
    for cell in entries:
        cfg = read(cell['config'])
        assets = cfg['assets']
        for key in ('modelEntry','modelVariant','modelInventory'):
            measurement.verify(assets[key])
        if measurement.sha(model_variant.__file__) != assets['modelVariant']['sha256']:
            raise ValueError('Catalog model writer differs')
        if not manifest.exists():
            model_variant.create(Path(assets['modelEntry']['path']).parent, assets['modelInventory']['path'],
                                 assets['modelInventory']['sha256'], scale, manifest.parent)
        if json.loads(manifest.read_bytes())['sourceInventorySha256'] != assets['modelInventory']['sha256']:
            raise ValueError('Inconsistent model inventory')
        anchor = read(cfg['charRuntime']['coordinateTemplates']['0.95'])
        base = anchor['sourceProvenance']['thresholdVariant']['sourceRequest']
        nominal = read(base)
        measurement.verify(cfg['cell']['pex'])
        measurement.verify(nominal['extractedNetlist'])
        if nominal['function'] != cell['function'] or nominal['extractedNetlist']['sha256'] != cfg['cell']['pex']['sha256']:
            raise ValueError('Nominal request does not bind selected physical cell')
        folder = out/cell['function']
        outputs[cell['function']] = measured_cell(folder,base,manifest,scale,prepare_only=prepare_only)
    result = dict(point=point_id, variables=v, catalog=campaign['catalog'], design=measurement.ref(report),
                  modelManifest=measurement.ref(manifest), cells=outputs)
    saved=out/('prepared-dff-inputs.json' if prepare_only else 'measurement.json')
    if saved.is_file() and json.loads(saved.read_bytes())!=result:
        raise ValueError('Existing sample receipt differs from verified cells')
    save(saved,result)
    if not marker.is_file():
        save(marker,identity)


def workflow_attempt(out, kind, expected, design, point_id):
    for index in range(1,10000):
        name = kind+'-workflow'
        workflow = out/(name if index==1 else f'{name}-attempt-{index}')
        if not workflow.exists():
            return workflow
        receipt = workflow/'receipt.json'
        if not receipt.is_file():
            continue
        saved = json.loads(receipt.read_bytes())
        if (any(saved[key]!=value for key,value in expected.items())
                or (('pointId' in saved or 'design' in saved)
                    and (saved.get('design')!=design or saved.get('pointId')!=point_id))):
            raise ValueError('Workflow belongs to different inputs')
        if saved['workflow']['status']=='awaiting-qualification':
            return workflow
    raise RuntimeError('Too many unfinished platform attempts')


def archived_dispatch_catalog(base, target, height, archive):
    from m02_archive_runtime_catalog import prepare as archive_catalog, reuse_inventory
    from m02_ibex_finish_from_floorplan import checked
    original=json.loads((base/'experimental-catalog.json').read_bytes())
    cell,=[row for row in original['cells'] if row['height']==height and row['function']=='DFF_RESET']
    runtime=read(cell['config'])['charRuntime']
    inventory=reuse_inventory(runtime,archive)
    source=json.loads(archive.read_bytes())
    if not target.exists():
        archive_catalog(base,cell['id'],[checked(a) for a in source['archives']],target,same_inventory=True)
    saved=json.loads((target/'runtime-source.json').read_bytes())
    if (saved['sourceCatalog']!=measurement.ref(base/'experimental-catalog.json')
            or saved['source']!=source['source'] or saved['archives']!=source['archives']
            or saved['inventory']!=measurement.ref(target/'char-inventory.json') or read(saved['inventory'])!=read(inventory)
            or (base/'recipe.json').read_bytes()!=(target/'recipe.json').read_bytes()):
        raise ValueError('Archived baseline catalog differs from the measured catalog or runtime')
    updated=json.loads((target/'experimental-catalog.json').read_bytes())
    expected={}
    for row in original['cells']:
        config=read(row['config'])
        binding=config.get('charRuntime',{})
        if binding.get('charInventory')!=source['source']:
            continue
        expected[row['id']]=row['config']
        binding['charInventory']=saved['inventory']
        dest=target/(row['id']+'.json')
        row['config']=measurement.ref(dest)
        if read(row['config'])!=config:
            raise ValueError('Archived cell changed beyond its runtime inventory')
    if updated!=original or saved['sourceConfigs']!=expected:
        raise ValueError('Archived baseline catalog changed its cell selection')
    return target


def baseline_runtime(report, out, runtime):
    local=out/'catalog-verified-runtime'
    if local.exists():
        return local/'runtime-source.json'
    if (out/'catalog-refs.json').exists() or any(out.glob('DFF_*-workflow*')):
        return None
    publication=report.parent/'m02-48-cell-access/platform-latch-v1/publication.json'
    if not publication.is_file():
        return None
    seed=json.loads(publication.read_bytes())
    if read(seed['workflow'])['design']!=measurement.ref(report):
        raise ValueError('Runtime donor belongs to another design')
    inventory=read(seed['entry']['config'])['charRuntime']['charInventory']
    archive=Path(inventory['path']).with_name('runtime-source.json')
    if not archive.is_file():
        return None
    record=json.loads(archive.read_bytes())
    if record['inventory']!=inventory:
        raise ValueError('Runtime donor differs from its published inventory')
    if record['source']==runtime['charInventory']:
        return archive
    return None


def pin_catalog_latches(source, target):
    from m02_async_state_campaign import latch_archives
    from m02_selected_dff_state_campaign import publish as save_json
    retained_ids = {p.stem for p in target.glob('*.json')}
    archives = latch_archives(source.parent,retained_ids=retained_ids,filename=source.name)
    if not archives and not target.exists():
        return source
    target.mkdir(exist_ok=True)
    def keep(path, value):
        if path.is_file():
            if json.loads(path.read_bytes())!=value:
                raise ValueError('Archived dispatch input changed: '+str(path))
        else:
            save_json(path,value)
    contents = json.loads(source.read_bytes())
    for cell in contents['cells']:
        if cell['id'] not in archives:
            continue
        config = read(cell['config'])
        producer = archives[cell['id']]
        config['charRuntime']['latchProducer'] = cell['charSemantics']['producer'] = producer
        pinned = target/(cell['id']+'.json')
        keep(pinned,config)
        cell['config'] = measurement.ref(pinned)
    pinned_catalog = target/'experimental-catalog.json'
    keep(pinned_catalog,contents)
    return pinned_catalog


def pin_dispatch_latches(catalog, target):
    source = catalog/'experimental-catalog.json'
    if pin_catalog_latches(source,target)==source:
        return catalog
    recipe = target/'recipe.json'
    source_recipe = (catalog/'recipe.json').read_bytes()
    if recipe.exists() and recipe.read_bytes()!=source_recipe:
        raise ValueError('Archived dispatch recipe differs from source')
    if not recipe.exists() or recipe.is_symlink():
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(dir=target,delete=False) as staged:
            staged.write(source_recipe)
        Path(staged.name).replace(recipe)
    return target


def dispatch(report, point_id, out, lock, runtime_source=None):
    record = json.loads((out/'measurement.json').read_bytes())
    campaign = json.loads(report.read_bytes())
    point, = [p for p in campaign['points'] if p['pointId'] == point_id]
    if (record['design'] != measurement.ref(report) or record['point'] != point_id
            or record['variables'] != point['variables'] or record['catalog'] != campaign['catalog']):
        raise ValueError('Measurement campaign differs from selected DOE point')
    measurement.verify(record)
    seed = Path(record['catalog']['path']).parent
    if measurement.ref(seed/'recipe.json') != campaign['recipe']:
        raise ValueError('Catalog and recipe belong to different campaigns')
    catalogs = out/'catalog'
    functions = ('DFF_RESET','DFF_SET')
    views={kind:producer_view(out/kind,record['cells'][kind]) for kind in functions}
    refs_file = out/'catalog-refs.json'
    if not catalogs.exists():
        publish(seed, catalogs, [views[k] for k in functions])
    height = point['variables']['cell_height_tracks']
    workflow_root = out
    archived=out/'catalog-verified-runtime'
    if runtime_source is None:
        catalog=json.loads((catalogs/'experimental-catalog.json').read_bytes())
        reset,=[row for row in catalog['cells'] if row['height']==height and row['function']=='DFF_RESET']
        runtime_source=baseline_runtime(report,out,read(reset['config'])['charRuntime'])
    if runtime_source:
        catalogs=archived_dispatch_catalog(catalogs,archived,height,runtime_source)
        workflow_root=catalogs
    pinned = out/'catalog-pinned-latch'
    if pinned.exists() or not refs_file.exists():
        resolved = pin_dispatch_latches(catalogs,pinned)
        if resolved!=catalogs:
            catalogs = workflow_root = resolved
    recovered = dict(recipe=measurement.ref(catalogs/'recipe.json'),
                     catalog=measurement.ref(catalogs/'experimental-catalog.json'))
    refs = json.loads(refs_file.read_bytes()) if refs_file.is_file() else recovered
    catalog = read(refs['catalog'])
    if (refs['catalog'] != measurement.ref(catalogs/'experimental-catalog.json')
            or refs['recipe'] != measurement.ref(catalogs/'recipe.json')
            or refs['recipe']['sha256'] != campaign['recipe']['sha256']):
        raise ValueError('Saved catalog or recipe differs from dispatch inputs')
    tools = Path(__file__).resolve().parent
    height = point['variables']['cell_height_tracks']
    for kind in functions:
        cell, = [c for c in catalog['cells'] if c['height']==height and c['function']==kind]
        expected = dict(catalog=refs['catalog'],recipe=refs['recipe'],cell=cell['id'],configSha256=cell['config']['sha256'])
        workflow = workflow_attempt(workflow_root,kind,expected,record['design'],point_id)
        env = dict(platform_env(), M02_KEEP_WORK='1', M02_CATALOG_DIR=str(catalogs), M02_CELL=cell['id'],
                   M02_CELL_POINT=point_id, M02_CELL_DESIGN=str(report), M02_CELL_WORKFLOW_OUT=str(workflow))
        scale = str(point['variables']['vth0Scale'])
        if read(cell['config'])['charRuntime']['coordinateTemplates'][scale] != record['cells'][kind]['request']:
            raise ValueError('Catalog does not bind selected measurement')
        fresh = not workflow.exists()
        if fresh:
            subprocess.run(['node','--import','tsx',str(tools/'run-real-cell-workflow.mjs')],cwd=tools.parents[1],env=env,check=True,pass_fds=(lock.fileno(),))
        receipt = json.loads((workflow/'receipt.json').read_bytes())
        if (any(receipt[key]!=value for key,value in expected.items())
                or (fresh and (receipt.get('pointId')!=point_id or receipt.get('design')!=record['design']))
                or receipt['identity']['variables'] != point['variables']):
            raise ValueError('Workflow does not match selected point')
        checker = tools.parents[1]/'evidence/acg-m02-7t-dff-extracted-v1/check-published.py'
        subprocess.run([sys.executable,str(checker),str(workflow),str(views[kind])],check=True)
    if not refs_file.exists():
        pending = refs_file.with_suffix('.pending')
        pending.write_text(json.dumps(refs,indent=2)+'\n')
        pending.replace(refs_file)



def inspect_dff_handoff(report, point_id, out, group=None):
    from m02_ibex_finish_from_floorplan import save
    root = Path(__file__).resolve().parents[2]
    refs_file = out/'catalog-refs.json'
    refs = json.loads(refs_file.read_bytes())
    campaign = json.loads(report.read_bytes())
    point, = [p for p in campaign['points'] if p['pointId'] == point_id]
    verifier = root/'evidence/acg-m02-architecture-doe-v1/verify-coordinate-group.mts'
    options = ['--library-group',group] if group else []
    result = subprocess.run(['node','--import','tsx',str(verifier),str(refs_file),'--inspect-point',point_id,*options],
                            cwd=root,env=platform_env(),check=True,stdout=subprocess.PIPE,text=True)
    checked = json.loads(result.stdout)
    selected = checked['point']
    if (selected['pointId'] != point_id or selected['variables'] != point['variables']
            or any(checked[k] != refs[k] for k in ('catalog','recipe'))):
        raise ValueError('Web preflight does not match the measured point and published library inputs')
    save(out/'post-dff-preflight.json',checked)
    missing = sorted({issue['master'] for issue in selected['issues']})
    if any(master in missing for master in ('dff_reset','dff_set')):
        raise ValueError(f'Published DFFs failed library preflight: {missing}')
    return missing


def reusable_floorplan(root, measured, library_dir):
    from m02_placement_stream import prepare, required
    path = root/'sampled-ibex-floorplan.json'
    if not path.is_file():
        return False
    handoff = json.loads(path.read_bytes())
    if (any(handoff.get(key) != measured[key] for key in ('point', 'design', 'variables'))
            or handoff.get('library') != measurement.ref(root/'sampled-library.json')):
        return False
    inputs = read(handoff['inputs'])
    if inputs['receipt'] != measurement.ref(library_dir/'receipt.json'):
        return False
    if required(library_dir):
        stream = prepare(library_dir)['stream']
        return inputs['views']['commonGds'] == stream and inputs['resolved']['GDS_FILES'] == [stream['path']]
    return True


def run_through(report, point_id, out, target, seed=None, runtime_source=None, capacitance_timeout=None):
    from m02_sample_latch import STAGES, process, publication_attempt
    from m02_sampled_ibex_pairs import await_publication, advance
    # This lock lives outside the output, which sample creates after checking the geometry.
    with (out.parent/f'.{out.name}.campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not (out/'measurement.json').is_file():
            sample(report,point_id,out)
        handoff = out/'sampled-ibex-floorplan.json'
        if target in ('library','floorplan','ibex') and runtime_source is None and (out/'sampled-library.json').is_file():
            from m02_architecture_doe import sampled_library_export
            from m02_sample_latch import floorplan_from_library
            measured = json.loads((out/'measurement.json').read_text())
            design = json.loads(report.read_text())
            if (measured['design']!=measurement.ref(report) or measured['point']!=point_id
                    or [row['variables'] for row in design['points'] if row['pointId']==point_id]!=[measured['variables']]):
                raise ValueError('Constructed library belongs to another experiment')
            _,library_dir = sampled_library_export(out,measured)
            if library_dir is None:
                raise ValueError('Missing verified eight-cell export')
            print(f'{point_id}: resumed verified eight-cell library {library_dir}',flush=True)
            if target != 'library' and not reusable_floorplan(out,measured,library_dir):
                floorplan_from_library(out,measured,library_dir)
        else:
            with (out/'.dispatch.lock').open('a') as dispatch_lock:
                fcntl.flock(dispatch_lock,fcntl.LOCK_EX)
                dispatch(report,point_id,out,dispatch_lock,runtime_source)
            print(f'{point_id}: verified both DFF workflows',flush=True)
            if target == 'dff':
                return
            missing = inspect_dff_handoff(report,point_id,out)
            print(f'{point_id}: remaining library preflight issues by master: {missing}',flush=True)
            if target == 'library' or not handoff.exists():
                stages = {'publish'} if publication_attempt(out).is_dir() else set(STAGES)-{'ibex'}
                process(out,stages,capacitance_timeout,library_only=target=='library')
        if target == 'library':
            print(f'{point_id}: verified eight-cell library export',flush=True)
            return
        await_publication(out)
        saved = json.loads(handoff.read_bytes())
        if saved['point'] != point_id or saved['design'] != measurement.ref(report):
            raise ValueError('Ibex handoff belongs to a different experiment')
        floorplan = read(saved['floorplan'])
        synthesis = read(saved['synthesis'])
        inputs = read(saved['inputs'])
        library = read(saved['library'])
        if (floorplan['source'] != saved['synthesis'] or synthesis['inputs'] != saved['inputs']
                or inputs['receipt'] != library['receipt'] or floorplan['pointId'] != point_id
                or floorplan['variables'] != saved['variables'] or floorplan['admission'] != library['admission']):
            raise ValueError('Floorplan differs from the sampled library or synthesis')
        measurement.verify(floorplan)
        print(f"{point_id}: verified floorplan ({floorplan['rows']} rows), {floorplan['database']['path']}",flush=True)
        if target == 'ibex':
            advance(out,seed=seed)


def prepare_campaign(report, directory):
    from m02_architecture_doe import campaign_measurements, prepared_campaign_points
    campaign = json.loads(report.read_bytes())
    if len({p['pointId'] for p in campaign['points']})!=len(campaign['points']):
        raise ValueError('Duplicate point identifier in input design')
    variables = {p['pointId']: p['variables'] for p in campaign['points']}
    directory.mkdir(parents=True,exist_ok=True)
    staged = prepared_campaign_points(directory, campaign)
    if any(read(binding)['design']!=measurement.ref(report) for binding in staged.values()):
        raise ValueError('Prepared DFF inputs belong to a different source design')
    measured = set()
    for root in campaign_measurements(directory):
        record = json.loads((root/'measurement.json').read_bytes())
        point = record['point']
        if (record['design']!=measurement.ref(report) or record['catalog']!=campaign['catalog']
                or record['variables']!=variables.get(point) or point in measured):
            raise ValueError('Incompatible or duplicate measurement in campaign: '+point)
        measured.add(point)
    remaining = []
    for point, settings in sorted(variables.items()):
        if point in measured or point in staged:
            continue
        if not supports_geometry(settings):
            remaining.append(point)
            continue
        if Path(point).name!=point or point in ('.','..'):
            raise ValueError('Invalid point directory name')
        out = directory/(point+'-measured-v1')
        with (directory/f'.{out.name}.campaign.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            sample(report,point,out,prepare_only=True)
    staged = prepared_campaign_points(directory, campaign)
    return dict(preparedDffInputs=sorted(staged), existingMeasurementManifests=sorted(measured),
                requiresDifferentDffGeometry=remaining)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', type=Path)
    parser.add_argument('point_id', nargs='?', help='One design point, omitted for --prepare-campaign')
    parser.add_argument('out', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--run-through',choices=('dff','library','floorplan','ibex'), help='Execute the sampled DFFs and all subsequent stages through the selected target')
    mode.add_argument('--prepare-campaign', action='store_true', help='Stage compatible pending DFF inputs across the design and list points requiring other geometries')
    mode.add_argument('--prepare-only', action='store_true', help='Materialize and verify the two exact-point DFF inputs without launching simulations')
    mode.add_argument('--dispatch', action='store_true', help='Publish both finished measurements in an isolated platform workflow')
    parser.add_argument('--seed',type=int,choices=(1,2,3),help='Run both Ibex branches for one assigned seed')
    parser.add_argument('--capacitance-timeout-seconds', type=int, help='Wall time for each new latch charge simulation')
    parser.add_argument('--runtime-source',type=Path,help='Verified archive of the pinned characterization helpers')
    args = parser.parse_args()
    if args.capacitance_timeout_seconds is not None and (args.capacitance_timeout_seconds<=0
            or args.run_through not in ('library','floorplan','ibex')):
        parser.error('Latch charge timeout requires a positive limit and a library, floorplan or Ibex target')
    if args.runtime_source and not (args.dispatch or args.run_through):
        parser.error('--runtime-source requires dispatch or a platform stage')
    if args.seed is not None and args.run_through!='ibex':
        parser.error('--seed requires the ibex stage')
    if args.prepare_campaign != (args.point_id is None):
        parser.error('Supply one point except when preparing the entire campaign')
    if args.prepare_campaign:
        with redirect_stdout(sys.stderr):
            summary = prepare_campaign(args.report.resolve(),args.out.resolve())
        print(json.dumps(summary,indent=2))
    elif args.run_through:
        run_through(args.report.resolve(), args.point_id, args.out.resolve(), args.run_through, args.seed,args.runtime_source,args.capacitance_timeout_seconds)
    elif args.dispatch:
        with (args.out/'.dispatch.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            dispatch(args.report.resolve(), args.point_id, args.out.resolve(),lock,args.runtime_source)
    else:
        out=args.out.resolve()
        with (out.parent/f'.{out.name}.campaign.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            sample(args.report.resolve(),args.point_id,out,prepare_only=args.prepare_only)
