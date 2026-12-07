"""Carry a published DFF update into the previous candidate's eight-cell and web workflow."""
import argparse
import fcntl
import tempfile
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_dff_pair_to_web import continue_pair
from m02_ibex_finish_from_floorplan import checked, save


def clock_repair_base(previous, inputs, updates, target):
    """Bind just the affected coordinate to its inspected pre-width template in a new catalog."""
    target.mkdir()
    catalog = read(previous/'experimental-catalog.json')
    for directory in updates:
        replacement = read(directory/'request.json')
        master = replacement['master']
        scale = replacement['sourceProvenance']['thresholdVariant']['scale']
        row, = [entry for entry in catalog['cells'] if entry['master']==master]
        config = load(row['config'])
        templates = config['charRuntime']['coordinateTemplates']
        if templates[scale]!=inputs['pair'][master]['template']:
            raise ValueError('Clock repair parent differs from selected candidate')
        prior = load(templates[scale])
        publication = load(read(directory/'preparation.json')['identity']['catalog'])
        parent, = [entry for entry in publication['cells'] if entry['id']==row['id'] and entry['master']==master]
        source = load(parent['config'])['charRuntime']['coordinateTemplates'][scale]
        base = load(source)
        removable = {'clockWidthEvidence','selectedAssertionEvidence','fullEventLoadEvidence','selectedQuietEvidence'}
        if ('clockWidthEvidence' not in prior or 'clockWidthEvidence' in base
                or prior['clockWidthEvidence']==replacement['clockWidthEvidence']
                or replacement!=dict(base,clockWidthEvidence=replacement['clockWidthEvidence'])
                or {k:v for k,v in prior.items() if k not in removable or k in base}!=base):
            raise ValueError('Clock repair changes the physical request or its earlier measurements')
        templates[scale] = source
        changed = target/(row['id']+'.json')
        save(changed,config)
        row['config'] = ref(changed)
    save(target/'experimental-catalog.json',catalog)
    (target/'recipe.json').write_bytes((previous/'recipe.json').read_bytes())
    return target


def combined_catalog(previous_inputs, publication, companion, output, *, clock_repair=False):
    from m02_bind_coordinate_templates import publish
    previous = checked(previous_inputs['catalog']).parent
    updates = []
    for directory in (publication,companion):
        request = read(directory/'request.json')
        original = previous_inputs['pair'][request['master']]['template']
        if original != ref(directory/'request.json'):
            updates.append(directory)
    if not updates:
        return previous
    identity = dict(base=previous_inputs['catalog'], recipe=previous_inputs['recipe'],
                    publication=ref(publication/'published-check.json'), companion=ref(companion/'request.json'))
    if clock_repair:
        identity['clockRepair'] = True
    output.mkdir(parents=True, exist_ok=True)
    with (output/'catalog.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        marker = output/'catalog-selection.json'
        if marker.exists():
            row = read(marker)
            if row['inputs'] != identity:
                raise ValueError('Existing candidate catalog uses different publications')
            return checked(row['catalog']).parent
        if ref(previous/'recipe.json') != identity['recipe']:
            raise ValueError('Previous candidate recipe differs')
        # A previous direct handoff may already bind the published catalog. Preserve
        # that run only if the other library entries match the selected parent.
        prior_inputs = output/'inputs.json'
        if prior_inputs.is_file():
            old_catalog = checked(read(prior_inputs)['catalog'])
            direct = publication/'catalog/experimental-catalog.json'
            if old_catalog == direct:
                baseline = load(previous_inputs['catalog'])
                candidate = read(direct)
                changed = {read(d/'request.json')['master'] for d in updates}
                untouched = lambda cat: [row for row in cat['cells'] if row.get('master') not in changed]
                if (untouched(baseline)!=untouched(candidate)
                        or read(direct.parent/'recipe.json')!=read(previous/'recipe.json')):
                    raise ValueError('Archived direct catalog changed unrelated entries')
                for directory in (publication,companion):
                    req = read(directory/'request.json')
                    entry, = [e for e in candidate['cells'] if e.get('master')==req['master']]
                    scale = req['sourceProvenance']['thresholdVariant']['scale']
                    if load(entry['config'])['charRuntime']['coordinateTemplates'][scale]!=ref(directory/'request.json'):
                        raise ValueError('Archived catalog selects a different DFF')
                return direct.parent
        target = Path(tempfile.mkdtemp(dir=output,prefix='joined-'))/'catalog'
        if clock_repair:
            previous = clock_repair_base(previous,previous_inputs,updates,target.parent/'base')
        publish(previous,target,updates,refresh_unselected_latches=False)
        from m02_archive_runtime_catalog import carry_publication_runtime
        target = carry_publication_runtime(target,updates)
        save(marker,dict(inputs=identity,catalog=ref(target/'experimental-catalog.json')))
        return target


def verified_change(publication):
    change = read(publication/'request.json')
    if not all((publication/name).is_file() for name in ('published-check.json','library-item.json','candidate-selection.json')):
        from m02_publish_dff_release import finish_publication
        finish_publication(publication)
    published = read(publication/'published-check.json')
    selected = read(publication/'candidate-selection.json')
    cell, = selected['cells']
    workflow = read(checked(published['platform']))['workflow']
    if (cell['workflowId'] != workflow['id'] or cell['masterName'] != change['master']
            or checked(cell['liberty']) != checked(published['liberty'])):
        raise ValueError('Selected and published Liberty differ')
    return change


def advance(previous, publication, output, fixtures, second=None, binding=None, *, clock_repair=False):
    delivery = read(previous/'delivery.json')
    inputs = read(checked(delivery['inputs']))
    qualification = checked(delivery['qualification'])
    web = read(qualification)
    point = web['coordinate']
    if (inputs['coordinate'] != point or delivery['candidate'] != web['candidate']
            or qualification != Path(inputs['web'])/'web-qualification.json'):
        raise ValueError('Previous candidate and qualification differ')
    parents = {read(checked(row['template']))['function']:checked(row['publication']).parent
               for row in inputs['pair'].values()}
    updates = [publication] if second is None else [publication,second]
    roles = set()
    for directory in updates:
        change = verified_change(directory)
        role = change['function']
        if role in roles or role not in parents or change['master'] not in inputs['pair']:
            raise ValueError('Publication is a duplicate or belongs to a different candidate cell')
        original = load(inputs['pair'][change['master']]['template'])
        if original['function'] != role or original['sourceProvenance'] != change['sourceProvenance']:
            raise ValueError('Published DFF role or coordinate differs')
        roles.add(role)
        parents[role] = directory
    if set(parents) != {'DFF_RESET','DFF_SET'}:
        raise ValueError('Expected reset and set DFFs in the previous candidate')
    companion, = [p for p in parents.values() if p != publication]
    catalog = combined_catalog(inputs,publication,companion,output,clock_repair=clock_repair)
    library = None
    if binding is not None and clock_repair:
        # A new qualification recipe gets its own receipts. Reuse the completed
        # library only after continue_pair verifies its coordinate and catalog.
        existing = output/'library'
        output = output/('qualification-'+ref(binding)['sha256'])
        prior = output/'inputs.json'
        if prior.is_file():
            library = Path(read(prior)['library'])
            if library not in (existing,output/'library'):
                raise ValueError('Unexpected library in qualification retry')
        elif (existing/'receipt.json').is_file() and read(existing/'receipt.json')['preparation']['status']=='constructed':
            library = existing
    result = continue_pair(point,catalog,[parents['DFF_RESET'],parents['DFF_SET']],
                         fixtures,binding if binding is not None else qualification.parent,checked(inputs['dataIndex']),Path(inputs['independent']),output,library=library)

    previous_widths = previous/'independent-async-widths/comparison.json'
    if previous_widths.is_file():
        from m02_release_measured_libraries import run
        selected = checked(load(result)['qualification'])
        run('m02_confirm_async_widths.py',selected,output/'independent-async-widths','--reuse',previous_widths)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('previous','publication','output','fixtures'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--companion',type=Path,help='Advance the other DFF in the same eight-cell build')
    parser.add_argument('--binding',type=Path,help='Qualification binding for the new candidate')
    args=parser.parse_args()
    advance(*(path.resolve() for path in (args.previous,args.publication,args.output,args.fixtures)),
            second=args.companion.resolve() if args.companion else None,
            binding=args.binding.resolve() if args.binding else None)
