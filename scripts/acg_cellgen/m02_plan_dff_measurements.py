"""Match replayed event evidence to the two DFFs in an actual web candidate."""
import argparse
import hashlib
import os
import tempfile
from pathlib import Path

from dff_producer import ref, require
from m02_7t_dff_catalog import read
from m02_dff_event_windows import archive_windows
from m02_dff_pex_event import read_sources
from m02_ibex_finish_from_floorplan import checked, save
from sequential_bridge_contract import canonical, expected_metrics

# These additions annotate an existing measurement request after acquisition.
ANNOTATIONS={'selectedAssertionEvidence','selectedQuietEvidence','fullEventLoadEvidence','clockWidthEvidence','extractedInputLoadEvidence','extractedQuietEvidence','extractedAssertionEvidence'}


def freeze_inventories(paths, directory):
    """Bind plans to immutable coverage snapshots while acquisition continues."""
    snapshots = []
    for source in paths:
        data = source.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory/(digest+'.json')
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=directory) as tmp:
                tmp.write(data)
                tmp.flush()
                try:
                    os.link(tmp.name,target)
                except FileExistsError:
                    pass
        require(target.read_bytes() == data, 'inventory snapshot differs')
        snapshots.append(target.resolve())
    return list(dict.fromkeys(snapshots))


def compatible(source,selected):
    require(all(k in selected and value==selected[k] for k,value in source.items()) and
            set(selected).difference(source)<=ANNOTATIONS,'measurement inputs or prior evidence differ')


def event_request_changed(source, selected):
    """Only published clock widths and assertion views may be superseded on reused event fixtures."""
    annotations = {'clockWidthEvidence','selectedAssertionEvidence'}
    changed = any(k in source and source[k]!=selected.get(k) for k in annotations)
    if changed:
        compatible({k:v for k,v in source.items() if k not in annotations},selected)
    else:
        compatible(source,selected)
    return changed


def check_selected_event_decks(request_path, pair):
    from m02_dff_pex_event import mapped
    if 'inputs' in pair:
        entry, templates = read_sources(pair['inputs']['index'])
        require(entry['event']==pair['event'], 'Archived normal event differs')
        request = read(request_path)
        decks = {side:mapped(request,entry,template,side=='direct') for side,template in templates.items()}
    else:
        from m02_dff_control_event import prepare
        entry,decks = prepare(request_path,pair['event']['id'])
        original = read(checked(pair['entry']))
        require(canonical({k:v for k,v in entry.items() if k!='request'})==canonical({k:v for k,v in original.items() if k!='request'}),
                'Selected control event setup differs')
    for side,deck in decks.items():
        require(checked(pair['results'][side]['deck']).read_text()==deck, 'Selected event stimulus differs: '+side)


def capture_identity(binding):
    """Compare independently replayed copies using both benches and their raw outputs."""
    comparison = read(checked(read(checked(binding['eventEnergy']))['source']))
    sides = comparison['results']
    require(set(sides) == {'direct', 'independent'}, 'Missing event measurement path')
    captures = {}
    for side, row in sides.items():
        checked(row['deck'])
        checked(row['waveform'])
        captures[side] = (row['deck']['sha256'], row['waveform']['sha256'], row['measurement'])
    return comparison['event'], captures


def require_same_capture(first, second):
    if first != second:
        require(capture_identity(first) == capture_identity(second), 'conflicting event sources')


def build(release,inventories):
    delivery=read(release/'delivery.json')
    inputs=read(checked(delivery['inputs']))
    web=read(checked(delivery['qualification']))
    require(web['coordinate']==inputs['coordinate'] and web['candidate']==delivery['candidate'],
            'candidate and release disagree')
    checked(web['library'])
    rows={}
    expected={}
    for master,item in inputs['pair'].items():
        selected=read(checked(item['template']))
        checked(item['publication'])
        require(selected['master']==master,'wrong release master')
        source,_=read_sources({'set':0,'reset':16}[selected['asyncControl']['kind']])
        expected[master]=expected_metrics(source['contract'])
        rows[master]=dict(template=item['template'],publication=item['publication'],replayed={},inventories=[])
    require(len(rows)==2,'two DFFs required')
    verified_windows = {}
    for inventory in inventories:
        before=ref(inventory)
        inv=read(inventory)
        source_path=checked(inv['request'])
        source=read(source_path)
        master=source['master']
        require(master in rows,'source cell not selected')
        row=rows[master]
        require(checked(inv['publication'])==source_path.parent/'published-check.json','source publication mismatch')
        selected_path = checked(row['template'])
        rebind = event_request_changed(source,read(selected_path))
        energy=inv['measured']['eventEnergy']
        cap=inv['measured']['capacitance']
        categories={'eventEnergy':energy,'capacitance':cap}
        for category,values in categories.items():
            domain={k for k,v in expected[master].items() if v['category']==category}
            require(set(values)<=domain and set(inv['missing'][category])==domain-set(values),'inventory domain differs')
        consumed=set()
        for key,stamp in energy.items():
            folder=checked(stamp).parent
            # Overlapping campaign snapshots often point to the exact same acquisition.
            # Keep this cache local to one build; a later run authenticates the raw waves again.
            identity = (source_path, folder, stamp['sha256'])
            if identity not in verified_windows:
                verified_windows[identity] = archive_windows(source_path, folder)
            require(stamp == verified_windows[identity], 'source windows differ')
            e=read(checked(stamp))
            if rebind:
                check_selected_event_decks(selected_path,read(checked(e['source'])))
            charge=ref(folder/'input-charge.json')
            c=read(checked(charge))
            require(e['metricKey']==key and c['metricKey'] not in consumed and cap.get(c['metricKey'])==charge and
                    c['stateWindows']==stamp and c['comparison']==e['source'],'unmatched charge and energy')
            consumed.add(c['metricKey'])
            eid=expected[master][key]['event']['id']
            refs=dict(eventEnergy=stamp,capacitance=charge)
            previous = row['replayed'].get(eid)
            if previous is None:
                row['replayed'][eid] = refs
            else:
                require_same_capture(previous, refs)
        require(consumed==set(cap) and ref(inventory)==before,'extra charge or changing inventory')
        row['inventories'].append(before)
    for master,row in rows.items():
        missing={'normal':[],'control':[]}
        selected=read(checked(row['template']))
        ctrl={'set':'S','reset':'R'}[selected['asyncControl']['kind']]
        for meta in expected[master].values():
            if meta['category']!='eventEnergy':continue
            event=meta['event']
            group='control' if event['input']==ctrl or event['before'][ctrl]==0 else 'normal'
            if event['id'] not in row['replayed']:missing[group].append(event['id'])
        require(len(row['replayed'])+sum(map(len,missing.values()))==36,'unexpected event count')
        row['withoutReplayEvidence']=missing
    return dict(candidate=web['candidate'],coordinate=web['coordinate'],qualification=delivery['qualification'],
                cells=rows)


def prior_inventories(plan_path, coordinate):
    plan = read(plan_path)
    qualification = read(checked(plan['qualification']))
    require(qualification['coordinate'] == plan['coordinate'] == coordinate and
            qualification['candidate'] == plan['candidate'], 'prior plan candidate or coordinate differs')
    return [checked(binding) for row in plan['cells'].values() for binding in row['inventories']]


def selected_normal_coverage(request):
    """Locate the normal-event acquisition referenced by the selected power tables."""
    evidence = request.get('extractedInputLoadEvidence')
    view = read(checked(evidence)).get('normalPower') if evidence else None
    return checked(read(checked(view))['coverage']) if view else None


def campaign_inventories(release, campaigns, directory):
    """Freeze partial campaign checkpoints and replay only evidence for selected DFF inputs."""
    from m02_dff_event_windows import collect
    delivery = read(release/'delivery.json')
    pair = read(checked(delivery['inputs']))['pair']
    inputs = freeze_inventories(campaigns, directory/'campaigns')
    inventories = []
    for snapshot in inputs:
        status = read(snapshot)
        identity = status.get('inputs', status)
        request = checked(identity['publication']).parent/'request.json'
        source = read(request)
        require(source['master'] in pair, 'campaign master not selected')
        compatible(source, read(checked(pair[source['master']]['template'])))
        if 'request' in identity:
            require(checked(identity['request']) == request, 'campaign request differs')
        normal = 'results' in status
        measured = status['results'] if normal else status['measured']
        require(isinstance(measured,dict) and identity['extractedNetlist' if normal else 'modelNetlist']
                == source['extractedNetlist'], 'campaign event inventory or PEX differs')
        if not measured:
            continue
        out = directory/('inventory-'+snapshot.stem+'.json')
        collect(request, [snapshot], out)
        inventories.append(out)
    return inventories


def selected_campaign_inventories(release, campaigns, directory):
    delivery = read(release/'delivery.json')
    pair = read(checked(delivery['inputs']))['pair']
    sources = [path.resolve() for path in campaigns]
    for item in pair.values():
        coverage = selected_normal_coverage(read(checked(item['template'])))
        if coverage and coverage not in sources:
            sources.append(coverage)
    return campaign_inventories(release, sources, directory) if sources else []


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('inventory',nargs='*',type=Path)
    p.add_argument('--prior-plan', action='append', default=[], type=Path,
                   help='Revalidate frozen inventories at the same coordinate; repeat to join independent acquisition jobs')
    p.add_argument('--campaign', action='append', default=[], type=Path,
                   help='Freeze and replay a live normal or control coverage file (repeatable)')
    p.add_argument('--complete-views', type=Path,
                   help='Export both full event inventories and read all input loads from measured Liberty views')
    p.add_argument('--power-views', type=Path,
                   help='Also export both DFFs with all measured event power tables and OpenSTA checks')
    p.add_argument('--view-master', help='Export a complete selected DFF while its companion is still being measured')
    args=p.parse_args()
    if args.view_master and not args.complete_views:
        p.error('--view-master requires --complete-views')
    if args.power_views and not args.complete_views:
        p.error('--power-views requires --complete-views')

    args.inventory.extend(selected_campaign_inventories(args.release.resolve(), args.campaign,
                                                       args.output.parent/'campaign-inventories'))
    if args.prior_plan:
        coordinate = read(args.release/'inputs.json')['coordinate']
        for prior in args.prior_plan:
            args.inventory.extend(prior_inventories(prior, coordinate))
    snapshots = freeze_inventories(args.inventory, args.output.parent/'event-inventory-snapshots')
    plan = build(args.release.resolve(), snapshots)
    save(args.output, plan)
    if args.complete_views:
        from m02_dff_complete_event_view import export_verified
        export_verified(plan, args.output.resolve(), args.complete_views.resolve(), args.view_master)

        if args.power_views:
            from m02_dff_full_power_view import build as build_power
            for master in ([args.view_master] if args.view_master else plan['cells']):
                build_power(args.complete_views.resolve()/'verification.json', master,
                            args.power_views.resolve()/master)
