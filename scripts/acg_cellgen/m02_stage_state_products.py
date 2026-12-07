"""Stage reproducible DFF products from completed four-arc campaigns for a selected coordinate."""
import argparse
import fcntl
import json
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_dff_catalog import read
from m02_dff_state_liberty import export
from m02_dff_state_producer import produce
from m02_selected_dff_state_campaign import COORDINATES, publish, selected_jobs
from m02_verify_paired_width_product import verify_outputs
from research_admission import read_json


def stage_coordinate(release, coordinate):
    root = release/'web-selected-event-power-v1'
    cells = {}
    for job in selected_jobs(release,root):
        if job['coordinate'] == coordinate:
            cells.setdefault(job['role'],[]).append(job)
    for jobs in cells.values():
        yield stage_cell(root,jobs)


def stage_cell(root,jobs):
    coordinate,role = jobs[0]['coordinate'],jobs[0]['role']
    exported = export(jobs,root/'independent-state-endpoints')
    if exported['status'] != 'exported':
        return dict(coordinate=coordinate,role=role,**exported)
    # Each candidate gets a distinct location even when it reuses the same master name.
    folder = root/'state-data-products'/jobs[0]['qualification']['sha256']/role
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'publication.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        request = dict(read_json(jobs[0]['request']),stateDataEvidence=exported['manifest'])
        template = folder/'request.json'
        if not template.exists():
            publish(template,request)
        if read(template) != request:
            raise ValueError('An existing template binds a different measurement')
        product = folder/'producer'
        if not product.exists():
            produce(template,product)
        verify_outputs(template,product,producer=produce)
        return dict(coordinate=coordinate,role=role,status='verified',product=str(product))


def stage_catalog(root, coordinate, rows):
    from m02_7t_dff_catalog import load, ref
    from m02_bind_coordinate_templates import publish as bind_catalog
    if (len(rows) != 2 or {row['role'] for row in rows} != {'set','reset'}
            or any(row['coordinate'] != coordinate or row['status'] != 'verified' for row in rows)):
        raise ValueError('Both verified state products from this coordinate are required')
    directories = []
    templates = {}
    qualification = None
    for row in sorted(rows,key=lambda item:item['role']):
        directory = Path(row['product']).parent
        template = ref(directory/'request.json')
        request = load(template)
        proof = load(request['stateDataEvidence'])
        selected = load(proof['qualification'])
        if (selected['coordinate'] != coordinate or request['function'] != 'DFF_'+row['role'].upper()
                or qualification is not None and qualification != proof['qualification']):
            raise ValueError('State products refer to different selections')
        qualification = proof['qualification']
        scale = request['sourceProvenance']['thresholdVariant']['scale']
        templates[request['master']] = (scale,template)
        directories.append(directory)
    source = load(selected['library'])['catalog']
    load(source)
    folder = root/'state-data-platform'/coordinate/qualification['sha256']
    folder.mkdir(parents=True,exist_ok=True)
    receipt = folder/'bound-catalog.json'
    with (folder/'catalog.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if receipt.exists():
            catalog = read(receipt)['catalog']
        else:
            out = Path(mkdtemp(prefix='publication-',dir=folder))/'catalog'
            bind_catalog(Path(source['path']).parent,out,directories,refresh_unselected_latches=False)
            catalog = ref(out/'experimental-catalog.json')
        matched = {}
        producer = ref(Path(__file__).with_name('m02_dff_state_producer.py'))
        for cell in load(catalog)['cells']:
            if cell['master'] in templates and cell.get('config'):
                scale,template = templates[cell['master']]
                runtime = load(cell['config'])['charRuntime']
                if runtime.get('coordinateTemplates',{}).get(scale) == template:
                    if runtime['coordinateSequentialProducers'][scale] != producer or cell['master'] in matched:
                        raise ValueError('Unbound or ambiguous state producer')
                    matched[cell['master']] = template
        if set(matched) != set(templates):
            raise ValueError('Catalog did not bind both state products')
        recipe = ref(Path(catalog['path']).with_name('recipe.json'))
        if load(recipe) != read(Path(source['path']).with_name('recipe.json')):
            raise ValueError('Catalog recipe differs from source')
        result = dict(coordinate=coordinate,qualification=qualification,source=source,catalog=catalog,
                      recipe=recipe,templates=matched,producer=producer)
        if receipt.exists() and read(receipt) != result:
            raise ValueError('Previous catalog receipt differs from current selection')
        if not receipt.exists():
            publish(receipt,result)
        return dict(status='bound',receipt=ref(receipt),catalog=catalog)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('--coordinate',required=True,choices=COORDINATES)
    parser.add_argument('--stage-catalog',action='store_true')
    args = parser.parse_args()
    rows = []
    for row in stage_coordinate(args.release.resolve(),args.coordinate):
        rows.append(row)
        print(json.dumps(row),flush=True)
    if args.stage_catalog:
        print(json.dumps(stage_catalog(args.release.resolve()/'web-selected-event-power-v1',args.coordinate,rows)),flush=True)
