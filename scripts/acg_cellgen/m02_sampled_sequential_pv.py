"""Run both Sky130 rule decks and named-port LVS on a sampled sequential GDS."""
import argparse
import fcntl
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp

from m02_buffer_route_pv import RECIPE, RECIPE_SHA, pv_container, verify_result
from m02_buffer_placement import checked, read, ref, save
from m02_sampled_sequential_gds import export


def report_route_rejection(error, point, function):
    location = Path(str(error).rsplit(': ', 1)[-1])
    receipt = location/'rejected-route.json' if location.is_dir() else location
    if receipt.name != 'rejected-route.json' or not receipt.is_file():
        return
    rejection = read(receipt)
    diagnostic = read(checked(rejection['diagnostics']))
    bounds = read(checked(rejection['bounds']))
    files = diagnostic['files']
    if bounds['plan'] != files['plan.json'] or bounds['database'] != files['routed.odb']:
        raise ValueError('Rejected route bounds refer to a different layout')
    checked(files['route-drc.rpt'])
    print(json.dumps(dict(point=point, function=function, status='rejected',
                          markerCount=diagnostic['markerCount'], rules=diagnostic['types'],
                          layers=diagnostic['layers'], outside=len(bounds['outside']),
                          report=files['route-drc.rpt'], receipt=ref(receipt))), file=sys.stderr, flush=True)


def verify_geometry(receipt):
    work = receipt.parent.parent
    geometry = read(receipt)
    gds = checked(geometry['gds'])
    for artifact in geometry['inputs']:
        checked(artifact)
    plan = read(work/'plan.json')
    reference = work/'reference.sp'
    recipe = checked(dict(path=str(RECIPE),sha256=RECIPE_SHA))
    ports = set(plan['externalPorts'])
    if set(geometry['ports']) != ports:
        raise ValueError('Sequential port set differs from planned source')
    with (receipt.parent/'pv.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        for prior in sorted(receipt.parent.glob('pv-*/physical.json')):
            saved = read(prior)
            if (saved['route'] != ref(receipt) or saved['source'] != ref(reference)
                    or saved['gds'] != ref(gds)):
                continue
            for key in ('command','reference','summary','log'):
                checked(saved[key])
            folder = prior.parent
            code = saved['returnCode']
            break
        else:
            folder = Path(mkdtemp(prefix='pv-',dir=receipt.parent))
            (folder/'run').mkdir()
            shutil.copyfile(gds,folder/'cell.gds')
            shutil.copyfile(reference,folder/'cell.sp')
            argv = [s.replace(str(recipe.parent),str(folder)).replace('/inputs/nand.','/inputs/cell.')
                    for s in read(recipe)]
            for flag in ('--cell','--topcell'):
                argv[argv.index(flag)+1] = plan['cell']
            argv[argv.index('--rm'):argv.index('--rm')] = ['--userns=keep-id','--user',f'{os.getuid()}:{os.getgid()}']
            argv, env = pv_container(argv)
            save(folder/'command.json',argv)
            with (folder/'run.log').open('x') as log:
                code = subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=330,
                    env=env).returncode
        if ref(folder/'cell.sp')['sha256'] != ref(reference)['sha256']:
            raise ValueError('PV reference differs from sampled schematic')
        result = verify_result(receipt,folder,plan['cell'],gds,reference,folder/'cell.sp',code,ports=ports)
        if result:
            raise ValueError('Independent physical verification failed: '+str(folder/'physical.json'))
        return folder/'physical.json'


def extract_and_check(campaign, point, function, physical_file, check_function, *, alternate_functional=None):
    from dff_producer import netlist_ports
    from m02_7t_fold_inverter_measure import check_latch_function
    from m02_buffer_placement import load
    from m02_interdigit_dff_source import verify
    from m02_interdigit_latch_source import prepare

    if alternate_functional is None:
        functional = prepare(campaign, point) if function == 'LATCH_N' else verify(campaign, point, function)
    else:
        functional = alternate_functional.resolve(strict=True)
        if function not in ('DFF_RESET', 'DFF_SET') or not functional.is_relative_to(campaign):
            raise ValueError('Alternate DFF evidence must belong to the campaign')
        expected = functional.parent/'schematic-dff.json'
        alternate = read(expected)
        if (alternate['point'], alternate['function']) != (point, function) or read(functional)['inputs']['schematic'] != ref(expected):
            raise ValueError('Alternate DFF evidence differs from selected point or function')
        check_latch_function(functional.parent, alternate, function, schematic=True)
    schematic = load(read(functional)['inputs']['schematic'])
    sample = schematic if function == 'LATCH_N' else load(schematic['source'])
    physical = read(physical_file)
    if (not physical['physicalPass'] or physical['source']['sha256'] != schematic['reference']['sha256']
            or sample['point'] != point or sample['design'] != ref(campaign/'sampled-cell-identities.json')):
        raise ValueError('Physical layout differs from the selected point schematic')
    catalog = load(load(sample['design'])['catalog'])
    entry, = [c for c in catalog['cells'] if c['height'] == sample['variables']['cell_height_tracks']
              and c['function'] == function]
    runtime = load(entry['config'])['charRuntime']
    request = load(runtime['pexTemplate'])
    request.update(cell=schematic['master'], ports=schematic['ports'], substrateNet='VSS', gds=physical['gds'])
    stage = runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    folder = physical_file.parent/'electrical'
    folder.mkdir(exist_ok=True)
    with (folder/'extraction.lock').open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        evidence = stage(folder, 'pex', request, runtime['pexInterpreter'], runtime['pexDriver'],
                         'extraction-evidence.json', 300 if function == 'LATCH_N' else 600)
        result = read(evidence)
        netlist = evidence.parent/'extracted.rc.spice'
        ports = netlist_ports(netlist, schematic['master'])
        if (result['status'] != 'PASS' or result['extractionScope'] != 'parasitic-rc'
                or not result['parasiticsIncluded'] or result['gdsSha256'] != physical['gds']['sha256']
                or result['extractedNetlistSha256'] != ref(netlist)['sha256']
                or sorted(ports) != sorted(schematic['ports'])):
            raise ValueError('Sequential extraction differs from the verified layout')
    local = folder/point
    local.mkdir(exist_ok=True)
    with (local/'function.lock').open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        name = 'extracted-latch.json' if function == 'LATCH_N' else 'extracted-dff.json'
        receipt = dict(point=point, variables=sample['variables'], design=sample['design'], physical=ref(physical_file),
                       master=schematic['master'], ports=ports, gds=physical['gds'], model=sample['model'],
                       modelManifest=sample['modelManifest'], netlist=ref(netlist), extraction=ref(evidence))
        save(local/name, receipt)
        if check_function:
            check_latch_function(local, receipt, function, timeout_seconds=240 if function == 'LATCH_N' else 900)
            if function in ('DFF_RESET', 'DFF_SET'):
                from m02_sampled_dff_controls import bind_post_layout
                bind_post_layout(campaign, point, function, local, positive=functional)
            return local/'functional.json'
        return local/name


def verified_contact_function(campaign, point, publication):
    from m02_buffer_placement import load
    from m02_sample_routed_latch_timing import selected

    publication = publication.resolve(strict=True)
    if not publication.is_relative_to(campaign) or publication.parent.name != point:
        raise ValueError('Contact function is outside the selected campaign point')
    contact = read(publication.with_name('contact-route.json'))
    access = load(contact['access'])
    if contact['publication'] != ref(publication):
        raise ValueError('Contact receipt refers to another functional waveform')
    for artifact in access['inputs']:
        checked(artifact)
    sample, _, _ = selected(point, publication)
    if sample.get('route') != access['route'] or sample['design'] != ref(campaign/'sampled-cell-identities.json'):
        raise ValueError('Verified contact route differs from the selected sample')
    return publication


def resume_latch_leakage(folder):
    from m02_7t_fold_inverter_measure import latch_leakage_readback, measure_latch_leakage
    from m02_latch_settling_retry import active_measurements

    root = folder/'leakage'
    root.mkdir(exist_ok=True)
    receipt = root/'receipt.json'
    with (root/'prepare.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        measurements = active_measurements(folder)
        raw_complete = all((measurements/name).is_file() for name in ('replay.json','leakage.json'))
        if receipt.is_file() or raw_complete:
            verified = latch_leakage_readback(folder)
            if receipt.is_file():
                if read(receipt) != verified:
                    raise ValueError('Stored leakage receipt differs from the selected sampled latch')
            else:
                save(receipt, verified)
            return receipt
    measure_latch_leakage(folder)
    return receipt


def finish_stage(campaign, args, result):
    if args.through == 'timing':
        out = result.parent/'timing'
        subprocess.run([sys.executable,Path(__file__).with_name('m02_sample_routed_latch_timing.py'),
                        args.point,result,out],check=True)
        result = out/'timing-replay.json'
    if args.through == 'leakage':
        result = resume_latch_leakage(result.parent)
    if args.through == 'charge-acquire':
        folder = result.parent/'charge'
        options = ([] if args.capacitance_timeout_seconds is None
                   else ['--capacitance-timeout-seconds', str(args.capacitance_timeout_seconds)])
        subprocess.run([sys.executable, Path(__file__).with_name('m02_sample_latch_charge_acquisition.py'),
                        args.point, result, folder, *options], check=True)
        result = folder/'acquisition-readback.json'
    if args.through == 'constraints':
        folder = result.parent
        subprocess.run([sys.executable, Path(__file__).with_name('m02_sample_routed_latch_constraints.py'),
                        args.point, result, folder/'extracted-latch.json', folder/'constraints'], check=True)
        result = folder/'constraints'/'acquisition.json'
    if args.through == 'assemble':
        folder=result.parent
        subprocess.run([sys.executable,Path(__file__).with_name('m02_folded_latch_assembly.py'),
                        args.point,folder,'--require-complete'],check=True)
        result=folder/'assembly.json'
    if args.through=='publish':
        from m02_7t_fold_inverter_publish import publish
        with (result.parent/'assembly.lock').open('a') as guard:
            fcntl.flock(guard,fcntl.LOCK_EX)
            publication=publish(campaign,args.point,'LATCH_N',latch_function=result)
            target=campaign/(args.point+'-dual-library')/'sampled-latch'/'published.json'
            target.parent.mkdir(exist_ok=True,parents=True)
            save(target,dict(publication=publication,assembly=ref(result.parent/'assembly.json')))
            result=checked(publication)
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('function',choices=('LATCH_N','DFF_RESET','DFF_SET'))
    parser.add_argument('--through', choices=('route','gds','extract','function','prepare','dff-timing','dff-leakage','dff-assemble','dff-pads','dff-contact-char','latch-pads','timing','leakage','constraints','charge-acquire','assemble','publish'), default='gds')
    parser.add_argument('--contact-layout', action='store_true')
    parser.add_argument('--contact-function', type=Path, help='Resume from the measured and routed contact layout')
    parser.add_argument('--capacitance-timeout-seconds', type=int)
    args = parser.parse_args()
    if args.contact_layout and (args.function!='LATCH_N' or args.through not in ('function','timing','leakage','constraints','charge-acquire','assemble','publish')):
        parser.error('Contact layout requires a latch function or measurement stage')
    if args.through in ('assemble','publish') and not args.contact_layout:
        parser.error('Sampled latch assembly requires the routed contact layout')
    if args.capacitance_timeout_seconds is not None and (
            args.through != 'charge-acquire' or args.capacitance_timeout_seconds <= 0):
        parser.error('A positive capacitance timeout requires charge acquisition')
    if args.through in ('prepare','dff-timing','dff-leakage','dff-assemble','dff-pads','dff-contact-char') and args.function == 'LATCH_N':
        parser.error('DFF preparation requires a trigger cell')
    if args.through in ('latch-pads','timing','leakage','constraints','charge-acquire','assemble','publish') and args.function != 'LATCH_N':
        parser.error('Latch measurement stages require LATCH_N')
    from m02_interdigit_latch_source import route_latch
    campaign = args.campaign.resolve()
    if args.contact_function:
        if not args.contact_layout:
            parser.error('--contact-function requires --contact-layout')
        functional = verified_contact_function(campaign, args.point, args.contact_function)
        print(finish_stage(campaign, args, functional))
        raise SystemExit(0)
    selected = campaign/(args.point+'-dual-library')/'sampled-triggers'/'DFF_SET'/'composed-contact.json'
    if args.function == 'DFF_SET' and args.through != 'route' and selected.is_file():
        from m02_dual_inversion_set import contact_stage
        print(contact_stage(campaign,args.point,read(selected),args.through))
        raise SystemExit(0)
    try:
        if args.function in ('DFF_RESET', 'DFF_SET'):
            from m02_guarded_placement_retry import stage_retry
            stage_retry(route_latch(campaign, args.point, args.function, placement_only=True))
        if args.function == 'DFF_RESET':
            from m02_9t_dual_reset_route import route_reset
            path = route_reset(campaign,args.point)
        else:
            path = route_latch(campaign,args.point,args.function)
    except ValueError as rejection:
        if not str(rejection).startswith((
                'Same cell geometry and routing recipe previously produced', 'Detailed route has')):
            raise
        if args.function == 'DFF_SET':
            from m02_9t_dual_set_route import repair_if_available
        elif args.function == 'LATCH_N':
            from m02_7t_dual_latch_route import repair_if_available
        else:
            report_route_rejection(rejection, args.point, args.function)
            raise
        path = repair_if_available(campaign,args.point)
        if path is None:
            report_route_rejection(rejection, args.point, args.function)
            raise
    if args.through == 'route':
        route = read(path)
        for name in ('bounds','database','drc','defFile','plan'):
            checked(route[name])
        bounds = read(checked(route['bounds']))
        if (bounds['outside'] or bounds['database'] != route['database'] or bounds['plan'] != route['plan']
                or checked(route['drc']).stat().st_size):
            raise ValueError('Route failed boundary or design-rule checks')
        print(path)
        raise SystemExit(0)
    physical = verify_geometry(export(path.parent))
    from m02_sampled_sequential_abstract import abstract
    abstract(physical)
    result = physical
    if args.through != 'gds':
        result = extract_and_check(args.campaign.resolve(),args.point,args.function,physical,args.through != 'extract')
    if args.through in ('prepare','dff-timing','dff-leakage','dff-assemble','dff-pads','dff-contact-char'):
        from m02_sampled_dff_request import assemble, prepare_request, measure_sample
        result = prepare_request(campaign, args.point, args.function, result)
        if args.through in ('dff-pads','dff-contact-char'):
            from m02_sampled_sequential_access import access
            result = access(campaign,result)
            if args.through == 'dff-contact-char':
                from m02_buffer_placement import load
                access_receipt = result
                view = load(load(read(access_receipt)['route'])['source'])
                contact_pv = checked(view['pv']).parent.parent/'physical.json'
                functional = extract_and_check(campaign,args.point,args.function,contact_pv,True)
                base = prepare_request(campaign,args.point,args.function,functional,access_receipt)
                from m02_sampled_trigger_publication import record_prepared
                record_prepared(campaign,args.point,args.function,base)
                for kind in ('timing','leakage'):
                    measure_sample(base,kind)
                from m02_sampled_trigger_publication import record
                result = record(campaign,args.point,args.function,assemble(base))
        elif args.through == 'dff-assemble':
            result = assemble(result)
        elif args.through.startswith('dff-'):
            result = measure_sample(result,args.through.removeprefix('dff-'))
    if args.through == 'latch-pads' or args.contact_layout:
        from m02_buffer_placement import load
        from m02_sampled_sequential_access import access
        extraction=load(read(result)['inputs']['extraction'])
        view=read(abstract(physical))['outputs']
        folder=result.parent/'contact-access'
        folder.mkdir(exist_ok=True)
        base=folder/'request.json'
        request=dict(master=extraction['master'],netlist=read(physical)['source'],gds=extraction['gds'],
                     lef=view['cell.lef'],lefEvidence=view['lef-evidence.json'],pins={n:n for n in extraction['ports']},
                     sourceProvenance=dict(point=args.point,variables=extraction['variables'],physical=ref(physical),
                                           design=extraction['design'],postLayoutFunction=ref(result)))
        with (folder/'prepare.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if base.exists() and read(base)!=request:
                raise ValueError('Stored latch contact request differs from the selected layout')
            if not base.exists():
                save(base,request)
        result=access(campaign,base)
        if args.contact_layout:
            access_receipt=result
            view=load(load(read(access_receipt)['route'])['source'])
            verified=checked(view['pv']).parent.parent/'physical.json'
            if read(verified)['gds']!=view['gds'] or read(verified)['summary']!=view['pv']:
                raise ValueError('Contact extraction requires the routed latch layout')
            result=extract_and_check(campaign,args.point,args.function,verified,True)
            save(result.parent/'contact-route.json',dict(publication=ref(result),access=ref(access_receipt)))
    print(finish_stage(campaign, args, result))
