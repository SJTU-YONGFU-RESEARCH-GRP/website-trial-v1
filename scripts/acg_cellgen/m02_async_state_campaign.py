"""Measure or resume M02 asynchronous pulse limits and package each confirmed cell for the platform."""
import argparse
import fcntl
import json
from pathlib import Path
from tempfile import mkdtemp

import m02_async_pulse_state_windows as pulse
from m02_7t_dff_catalog import read, ref
from m02_async_state_contract import verify as verify_contract
from m02_async_state_liberty import build, stage_product
from m02_selected_dff_state_campaign import COORDINATES, publish, selected_jobs
from research_admission import checked, read_json


def expanded_scan(row):
    if row['stateBracket']['status']!='unbracketed' or not row.get('probes'):
        return ()
    widths = sorted(map(int,row['probes']))
    states = {sample[path]['status'] for sample in row['probes'].values() for path in ('direct','independent')}
    if states=={'fail'} and widths[-1]<4000:
        return (*widths,4000)
    if states=={'pass'} and widths[0]>1021:
        return (1021,*widths)
    return ()


def process(release, root, job, available_only):
    coordinate,role = job['coordinate'],job['role']
    qualification = job['qualification']
    views = root/'async-state-libraries'/coordinate/role
    if (views/'manifest.json').exists():
        old = read(views/'manifest.json')
        if old['qualification']!=qualification:
            views = views/qualification['sha256']
    product = root/'async-state-products'/qualification['sha256']/role
    product.mkdir(parents=True,exist_ok=True)
    with (product/'campaign.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if (views/'manifest.json').is_file():
            measurement = checked(read(views/'manifest.json')['pulseMeasurement'])
        else:
            prior = root/f'async-pulse-window-{coordinate}-{role}-refined.json'
            measurement = product/'pulse-measurement.json'
            if prior.is_file():
                rows = read(prior)['cells']
                if len(rows)==1 and rows[0]['qualification']==qualification and rows[0]['request']==job['request']:
                    measurement = prior
            if not measurement.exists():
                if available_only:
                    return dict(status='awaiting-acquisition')
                row = pulse.audit(read_json(job['request']),widths=(1050,2600),refine_bounds=True,
                                 output=root/'pulse-probes'/job['request']['sha256'])
                publish(measurement,dict(protocol=ref(Path(pulse.__file__)),cells=[
                    dict(qualification=qualification,request=job['request'],coordinate=coordinate,role=role,**row)]))
        row, = read(measurement)['cells']
        if any(row[k]!=job[k] for k in ('qualification','request','coordinate','role')):
            raise ValueError('Selected asynchronous measurement belongs to another cell')
        widths = expanded_scan(row)
        expanded = product/'expanded-pulse-measurement.json'
        if widths and (not available_only or expanded.is_file()):
            if expanded.exists():
                record = read(expanded)
                if record['initial']!=ref(measurement) or record['protocol']!=ref(Path(pulse.__file__)):
                    raise ValueError('Expanded measurement belongs to another pulse scan')
            else:
                sample = pulse.audit(read_json(job['request']),widths=widths,refine_bounds=True,
                                     output=root/'pulse-probes'/job['request']['sha256'])
                record = dict(initial=ref(measurement),protocol=ref(Path(pulse.__file__)),cells=[
                    dict(qualification=qualification,request=job['request'],coordinate=coordinate,role=role,**sample)])
                publish(expanded,record)
            row, = record['cells']
            if any(row[k]!=job[k] for k in ('qualification','request','coordinate','role')):
                raise ValueError('Expanded measurement belongs to another selected cell')
            measurement = expanded
        if row['stateBracket']['status']!='verified':
            return dict(status='unresolved',measurement=ref(measurement),reason=row['stateBracket']['status'])
        manifest = build(release,measurement,views)
        verify_contract(checked(manifest),views/'contract-brackets.json')
        receipt = dict(status='verified',qualification=qualification,request=job['request'],views=manifest,
                       boundsPs=read_json(manifest)['boundsPs'],contract=ref(views/'contract-brackets.json'),
                       product=stage_product(manifest,product))
        publish(product/'campaign.json',receipt)
        return receipt


def latch_archives(parent, *, retained_ids=(), filename='experimental-catalog.json'):
    archives = {}
    for cell in read(parent/filename)['cells']:
        if cell['function']!='LATCH_N' or not cell.get('config'):
            continue
        runtime = read_json(cell['config'])['charRuntime']
        producer = runtime['latchProducer']
        path = Path(producer['path'])
        if cell['id'] not in retained_ids and path.is_file() and ref(path)==producer:
            continue
        archive = path.with_name(path.stem+'_'+producer['sha256'][:12]+path.suffix)
        binding = dict(producer,path=str(archive))
        checked(binding)
        if cell['charSemantics']['producer']!=producer:
            raise ValueError('Latch runtime and catalog disagree on the producer')
        archives[cell['id']] = binding
    return archives


def bind_latch_archives(catalog, archives):
    target = catalog/'experimental-catalog.json'
    contents = read(target)
    for cell in contents['cells']:
        if cell['id'] in archives:
            config = read_json(cell['config'])
            producer = archives[cell['id']]
            if config['charRuntime']['latchProducer']['sha256']!=producer['sha256']:
                raise ValueError('Frozen latch producer differs from the selected bytes')
            config['charRuntime']['latchProducer'] = cell['charSemantics']['producer'] = producer
            pinned = catalog/(cell['id']+'-archived.json')
            publish(pinned,config)
            cell['config'] = ref(pinned)
    publish(target,contents)


def bind_coordinate(root, coordinate, rows, parent, *, folder=None):
    from m02_bind_coordinate_templates import publish as bind
    from m02_dff_pair_to_web import selected_pair
    from m02_stage_state_products import stage_catalog, stage_coordinate
    if set(rows)!={'reset','set'} or any(r['status']!='verified' for r in rows.values()):
        raise ValueError('Both verified asynchronous state products are required')
    qualification = rows['reset']['qualification']
    if rows['set']['qualification']!=qualification or read_json(qualification)['coordinate']!=coordinate:
        raise ValueError('The two DFFs use different web selections')
    if parent is None:
        state = stage_catalog(root,coordinate,list(stage_coordinate(root.parent,coordinate)))
        parent = checked(state['catalog']).parent
    source = ref(parent/'experimental-catalog.json')
    if folder is None:
        folder = root/'async-state-platform'/coordinate/qualification['sha256']/source['sha256']
    archives = latch_archives(parent)
    if archives:
        folder = folder/'archived-latch-runtime'
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'catalog.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        receipt = folder/'bound-catalog.json'
        publications = [checked(rows[role]['product']).parent.parent for role in ('reset','set')]
        recorded = read(receipt) if receipt.is_file() else None
        identity = dict(qualification=qualification,coordinate=coordinate,source=source)
        if recorded is not None:
            if any(recorded.get(key)!=value for key,value in identity.items()):
                raise ValueError('Saved paired catalog differs from the measured inputs')
            catalog = checked(recorded['catalog']).parent
        else:
            catalog = Path(mkdtemp(prefix='publication-',dir=folder))/'catalog'
            bind(parent,catalog,publications,refresh_unselected_latches=False)
            if archives:
                bind_latch_archives(catalog,archives)
        if latch_archives(catalog):
            raise ValueError('Paired catalog still contains a stale latch producer')
        pair = selected_pair(coordinate,catalog,publications)
        if read(catalog/'recipe.json')!=read(parent/'recipe.json'):
            raise ValueError('Different library recipe after binding async state products')
        result = dict(identity,catalog=ref(catalog/'experimental-catalog.json'),recipe=ref(catalog/'recipe.json'),pair=pair)
        if recorded is not None:
            if recorded!=result:
                raise ValueError('Saved paired catalog differs from the measured inputs')
        else:
            publish(receipt,result)
        return ref(receipt)


def resume_catalog(release, root, receipt, coordinate=None):
    receipt = receipt.resolve(strict=True)
    plan = read(receipt)
    selected = plan['coordinate']
    if selected not in COORDINATES or coordinate and coordinate!=selected:
        raise ValueError('Requested coordinate differs from the saved catalog')
    parent = checked(plan['source']).parent
    qualification = checked(plan['qualification'])
    if read(qualification)['coordinate']!=selected or not qualification.is_relative_to(root):
        raise ValueError('Catalog qualification belongs to another release or coordinate')
    expected = root/'async-state-platform'/selected/plan['qualification']['sha256']/plan['source']['sha256']
    if latch_archives(parent):
        expected = expected/'archived-latch-runtime'
    if receipt!=expected/'bound-catalog.json' or plan['source']!=ref(parent/'experimental-catalog.json'):
        raise ValueError('Saved catalog is outside the measured delivery directory')
    rows = {}
    for job in selected_jobs(release,root):
        if job['coordinate']!=selected or job['arc']!='setup-rise':
            continue
        role = job['role']
        row = read(root/'async-state-products'/plan['qualification']['sha256']/role/'campaign.json')
        if row['qualification']!=plan['qualification'] or any(row[k]!=job[k] for k in ('qualification','request')):
            raise ValueError('Archived measurement differs from the selected input')
        checked(row['contract'])
        rows[role] = row
    return bind_coordinate(root,selected,rows,parent)


def deliver(release, binding, through):
    from m02_dff_pair_to_web import confirm_candidate, confirm_export, finish_coordinate, recover_web, run
    from m02_web_candidate_from_release import resolve_binding, submit
    plan = read_json(binding)
    coordinate = plan['coordinate']
    catalog = checked(plan['catalog']).parent
    directory = checked(binding).parent
    library = directory/'library'
    web = directory/'web'
    settings = resolve_binding(checked(plan['qualification']).parent,coordinate)
    with (directory/'delivery.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        finish_coordinate(coordinate,catalog,library)
        if not (library/'export/library-manifest.json').is_file():
            run('m02-export-library.mjs',library)
        run('m02_archive_library_views.py',library)
        confirm_export(library,coordinate,catalog,plan['pair'])
        result = dict(binding=binding,library=ref(library/'receipt.json'),archive=ref(library/'merged-release-check.json'))
        publish(directory/'delivery-library.json',result)
        if through in ('web','ibex-inputs'):
            if not web.exists():
                submit(library,release,settings,web)
            elif not (web/'web-qualification.json').is_file():
                recover_web(web,library,coordinate,settings,release)
            selected = confirm_candidate(web,library,coordinate,settings)
            if any(check['status']=='mismatch' for check in selected['checks']):
                raise ValueError('Selected web candidate reports a measurement mismatch')
            pulses = selected.get('dffAsyncState',{})
            if set(pulses)!=set(plan['pair']) or any(pulses[m]['source']!=read_json(row['template'])['asyncStateEvidence']
                                                     for m,row in plan['pair'].items()):
                raise ValueError('Web candidate did not select both measured pulse views')
            result.update(candidate=selected['candidate'],qualification=ref(web/'web-qualification.json'),checks=selected['checks'])
            publish(directory/'delivery-web.json',result)
            from m02_selected_constraint_coverage import coverage
            publish(web/'selected-constraint-coverage.json',coverage(web/'web-qualification.json'))
        if through=='ibex-inputs':
            run('m02_confirm_async_widths.py',web/'web-qualification.json',directory/'independent-async-widths',
                '--prepare-ibex',directory/'ibex')
            result['ibexPulseReadback'] = ref(directory/'ibex/independent-async-width-readback/verification.json')
            if any('clockStateEvidence' in read_json(item['template']) for item in plan['pair'].values()):
                from m02_candidate_clock_widths import verify_prepared_clocks
                result['ibexClockReadback'] = verify_prepared_clocks(web/'web-qualification.json',directory/'ibex/inputs.json',
                                                                     directory/'ibex/web-clock-state-readback.json')
            if any('releaseStateEvidence' in read_json(item['template']) for item in plan['pair'].values()):
                from m02_selected_assertion_timing import release_constraints
                readback = directory/'ibex/web-release-state-readback.json'
                release_constraints(web/'web-qualification.json',readback,backend_inputs=directory/'ibex/inputs.json')
                result['ibexReleaseStateReadback'] = ref(readback)
        receipt = directory/('delivery-'+through+'.json')
        if through=='ibex-inputs':
            publish(receipt,result)
            from m02_verify_selected_library_family import register_ibex_delivery
            register_ibex_delivery(release,receipt)
        return ref(receipt)


def async_ibex_qualification(release, binding):
    from m02_verify_selected_library_family import delivered_selection, register_ibex_delivery
    receipt = checked(binding).with_name('delivery-ibex-inputs.json')
    if not receipt.is_file():
        receipt = checked(deliver(release,binding,'ibex-inputs'))
    delivery = read(receipt)
    if delivery['binding']!=binding:
        raise ValueError('Ibex delivery belongs to another paired catalog')
    coordinate, entry = delivered_selection(release,receipt)
    inputs = read(release/entry['backendInputs']['path'])
    checked(inputs['views']['liberty'])
    selected = release/'delivered-web-qualifications.json'
    if not selected.is_file() or read(selected).get(coordinate)!=entry:
        register_ibex_delivery(release,receipt)
    return checked(delivery['qualification'])


def deliver_through(release, receipt, through, *, available_only=False):
    if through!='release-ibex-inputs':
        return deliver(release,receipt,through)
    from m02_clock_state_delivery import deliver_release_after_clock, measure_high_pair, prepare
    qualification = async_ibex_qualification(release,receipt)
    clocks = measure_high_pair(release,qualification,[1600,2700],replay=available_only,selected_low=True)
    return deliver_release_after_clock(release,prepare(release,qualification,clocks),acquire=not available_only)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('--coordinate',choices=COORDINATES)
    parser.add_argument('--role',choices=('reset','set'))
    parser.add_argument('--available-only',action='store_true',help='Process completed measurements without launching new acquisitions')
    parser.add_argument('--stage-catalog',action='store_true',help='Bind both verified DFFs into each coordinate catalog')
    parser.add_argument('--catalog-parent',type=Path,help='Use a specific measured parent catalog for one coordinate')
    parser.add_argument('--through',choices=('library','web','ibex-inputs','release-ibex-inputs'),help='Continue through library export, web, Ibex input readback, or clock and release measurements through final Ibex input readback')
    parser.add_argument('--resume-catalog',type=Path,help='Continue delivery from a verified paired catalog without repeating acquisitions')
    args=parser.parse_args()
    if args.resume_catalog:
        if not args.through or args.role or args.catalog_parent or args.stage_catalog:
            parser.error('--resume-catalog requires --through and an existing paired catalog')
        release = args.release.resolve()
        receipt = resume_catalog(release,release/'web-selected-event-power-v1',args.resume_catalog,args.coordinate)
        delivery = deliver_through(release,receipt,args.through,available_only=args.available_only)
        print(json.dumps(dict(catalogReceipt=receipt,delivery=delivery)),flush=True)
        return 0
    args.stage_catalog = args.stage_catalog or bool(args.through)
    if args.role and args.stage_catalog or args.catalog_parent and not (args.stage_catalog and args.coordinate):
        parser.error('Catalog staging needs both roles; an explicit parent needs a single coordinate')
    release = args.release.resolve()
    root = release/'web-selected-event-power-v1'
    success = True
    rows = {}
    for job in selected_jobs(release,root):
        if (job['arc']!='setup-rise' or args.coordinate and args.coordinate!=job['coordinate']
                or args.role and args.role!=job['role']):
            continue
        try:
            result = process(release,root,job,args.available_only)
        except Exception as error:
            result = dict(status='failed',error=str(error))
        print(json.dumps(dict(coordinate=job['coordinate'],role=job['role'],**result)),flush=True)
        success &= result['status']=='verified'
        rows.setdefault(job['coordinate'],{})[job['role']] = result
        coordinate = job['coordinate']
        cells = rows[coordinate]
        if args.stage_catalog and len(cells)==2 and all(row['status']=='verified' for row in cells.values()):
            try:
                receipt = bind_coordinate(root,coordinate,cells,args.catalog_parent.resolve() if args.catalog_parent else None)
                print(json.dumps(dict(coordinate=coordinate,catalogReceipt=receipt)),flush=True)
                if args.through:
                    delivery = deliver_through(release,receipt,args.through,available_only=args.available_only)
                    print(json.dumps(dict(coordinate=coordinate,delivery=delivery)),flush=True)
            except Exception as error:
                success = False
                print(json.dumps(dict(coordinate=coordinate,status='delivery-failed',error=str(error))),flush=True)
    return 0 if success else 1


if __name__=='__main__':
    raise SystemExit(main())
