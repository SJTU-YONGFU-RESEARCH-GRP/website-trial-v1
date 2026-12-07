"""Verify external NAND2 access or characterize a routed 7T or 9T interdigit sample."""
import argparse
import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked


def verify_route(pads, variables=None):
    route = read(pads/'route.json')
    physical = load(route['source'])
    pad = read(pads/'pad-readback.json')
    expected = {pin: (xy if isinstance(xy[0],list) else [xy]) for pin,xy in pad['centersNm'].items()}
    count, = {len(positions) for positions in expected.values()}
    if (physical['point'] != pad['point'] or route['coveredCentersNm'] != expected
            or physical['gds']['sha256'] != pad['gdsSha256'] or physical['pv']['sha256'] != pad['pvSha256']):
        raise ValueError('Stored access proof differs from the verified pad layout')
    if variables is not None:
        height=variables['cell_height_tracks']
        phase=variables['pin_offset_phase']
        proof=load(physical['lefEvidence'])
        if (variables['tx_arrangement']!='interdigit' or proof['siteHeightNm']!=300*height
                or count!=variables['pin_access_count'] or set(expected)!={'A','B','Y'}
                or pad['orders']!=['ABAB','AABBAABB']
                or any((x-230)%460 or (y-170-340*phase)%680 for coords in expected.values() for x,y in coords)):
            raise ValueError('Routed NAND2 windows do not match the sampled geometry')
    for role in ('gds', 'pv', 'lef', 'windows', 'lefEvidence', 'plan'):
        checked(physical[role])
    verify_contact_cases(route,expected,count)
    return ref(pads/'route.json')


def verify_contact_cases(route,expected,count):
    if set(route['cases']) != {f'window-{i+1}' for i in range(count)}:
        raise ValueError('Missing routed window')
    for i in range(count):
        case=route['cases'][f'window-{i+1}']
        for role in ('layout', 'database', 'route'):
            checked(case[role])
        selection = load(case['nativeSelection'])
        if selection['selected'] != {pin:positions[i] for pin,positions in expected.items()} or checked(case['drc']).stat().st_size:
            raise ValueError('Native selection or routing rules failed')
        if 'Read back all routed signals' not in checked(case['connectivity']).read_text().splitlines():
            raise ValueError('Missing native connectivity check')
        detected = [line for control in case['openChecks'] for line in checked(control).read_text().splitlines()
                    if line.startswith('Detected open signal ')]
        if sorted(detected) != sorted('Detected open signal '+pin for pin in expected):
            raise ValueError('Incomplete native wire-open controls')


def matches_geometry(variables):
    return (variables['cell_height_tracks'],variables['tx_arrangement']) in ((7,'interdigit'),(9,'interdigit')) and variables['pin_access_count'] in (1,2) and variables['pin_offset_phase'] in (0,1)


def geometry_folder(count,phase,height=9):
    if height==7:
        return f'access-{count}-1-extended-v2' if phase else f'access-{count}-0'
    if count==2:
        return 'dual-phase-one-spacing' if phase else 'dual-phase-zero'
    return 'phase-one-explicit-pins' if phase else 'phase-zero-explicit-pins'


def derived_inverter_workspace(layout, variables, point=None):
    coordinate = tuple(variables[key] for key in ('cell_height_tracks', 'pin_access_count', 'pin_offset_phase'))
    if point is not None and coordinate == (9, 1, 1):
        full = layout/'kpex-full-rc-v1'
        receipt = Path('platform')/point/'verified-window-profile/publication.json'
        if (layout/receipt).is_file() and not (full/receipt).is_file():
            return layout
        return full
    if point is not None and coordinate == (7, 2, 1):
        donor = layout.parent.parent
        if electrical_workspace(donor, variables, point) != donor:
            return layout/'kpex-full-rc-v1'
    return layout/'kpex-full-rc-v1' if coordinate == (7, 1, 1) else layout


def electrical_workspace(layout, variables, point=None):
    # Keep the original reduced extraction and its failed publication available.
    coordinate = (variables['cell_height_tracks'], variables['pin_access_count'], variables['pin_offset_phase'])
    if point is not None and coordinate == (7, 2, 1):
        legacy = layout/'platform'/point/'verified-window-profile/publication.json'
        if legacy.is_file():
            return layout
        return layout/'kpex-full-rc-v1'
    if coordinate == (7, 1, 0):
        return layout/'kpex-full-rc-v1'
    return layout


def bind_composed_extraction(campaign, runtime):
    workspace=campaign/'interdigit-nand-placement-v1/h7-composed-source-v1/access-1-0/kpex-full-rc-v1'
    bind_full_rc(runtime,workspace)


def bind_full_rc(runtime, workspace):
    base = workspace/'runtime'
    driver = ref(base/'pex_kpex.py')
    fence = read(base/'fence/receipt.json')
    inventory = read(base/'inventory/receipt.json')
    inventory_ref = ref(base/'inventory/inventory.json')
    if inventory_ref['sha256'] != inventory['inventory']['sha256']:
        raise ValueError('Observed PEX inventory changed')
    files = load(inventory_ref)['trees']['pexAdapterSources']['files']
    if (fence['pexDriverSha256'] != driver['sha256'] or fence['sameProcessGroup'] is not True
            or fence['cancelTest'] != 'PASS' or fence['hardKillTest'] != 'PASS'
            or not any(f['path'] == driver['path'] and f['sha256'] == driver['sha256'] for f in files)):
        raise ValueError('Full-RC driver differs from the observed runtime')
    template = ref(workspace/'measured.json')
    if load(template).get('preserveSmallCapacitances') is not True:
        raise ValueError('Expected an unreduced extraction template')
    runtime.update(pexDriver=driver, pexTemplate=template, pexInventory=inventory_ref,
                   processFenceEvidence=ref(base/'fence/receipt.json'))


def prepare_explicit_pins(base, pads, phase=1, count=1):
    """Rebuild the pin-marked input and rerun PV when the retained result is absent."""
    source = base/'phase-one'
    geometry = source if (phase,count)==(1,1) else pads/'source'
    if not (geometry/'centers.json').exists():
        geometry.mkdir(exist_ok=True)
        subprocess.run(['klayout','-b','-r',base/'phase-one.py','-rd','pin_phase='+str(phase),'-rd','window_count='+str(count),'-rd','layout_dir='+str(geometry)],check=True)
    if not (pads/'nand.gds').exists():
        trial = source/'explicit-pins'
        if (phase,count)==(1,1) and (trial/'pins.gds').exists():
            shutil.copyfile(trial/'pins.gds',pads/'nand.gds')
        else:
            request = read(source/'electrical/pex-1/output/extraction-evidence.json')
            interpreter = Path(request['command'][0])
            if interpreter.resolve() != checked(request['pythonExecutable']).resolve():
                raise ValueError('KLayout Python interpreter differs from recorded extraction')
            subprocess.run([str(interpreter),trial/'check_pins.py',geometry,pads/'nand.gds'],check=True)
    for original in (source/'nand.sp',geometry/'centers.json'):
        target = pads/original.name
        if not target.exists():
            shutil.copyfile(original,target)
        if ref(target)['sha256'] != ref(original)['sha256']:
            raise ValueError('Pin-marked input differs from original: ' + original.name)
    if (pads/'run/pv_summary.json').exists():
        return
    from m02_7t_dff_catalog import save
    cmd = read(source/'command.json')
    for directory, mount in [(source, ':/inputs:ro'), (source/'run', ':/out:rw')]:
        original = str(directory) + mount
        if cmd.count(original) != 1:
            raise ValueError('Unexpected PV mount: ' + original)
        cmd[cmd.index(original)] = str(pads/directory.relative_to(source)) + mount
    pos = cmd.index('run') + 1
    cmd[pos:pos] = ['--userns=keep-id','--user',f'{os.getuid()}:{os.getgid()}']
    (pads/'run').mkdir(exist_ok=True)
    save(pads/'command.json',cmd)
    runtime = str(Path(cmd[cmd.index('--runroot')+1]).parent)
    with (pads/'pv-keep-id.log').open('w') as log:
        subprocess.run(cmd, env=dict(os.environ,XDG_RUNTIME_DIR=runtime), stdout=log, stderr=subprocess.STDOUT, check=True)


def run(campaign, measure=False, publish=False, point='m02-28'):
    design = read(campaign/'sampled-cell-identities.json')
    variables, = [row['variables'] for row in design['points'] if row['pointId']==point]
    if not matches_geometry(variables):
        raise ValueError('Selected sample differs from the routed interdigit geometry')
    height=variables['cell_height_tracks']
    base=campaign/'interdigit-nand-placement-v1'/f'h{height}-composed-source-v1'
    shared=base.parent/'h9-composed-source-v1'
    phase = variables['pin_offset_phase']
    count=variables['pin_access_count']
    pads=base/geometry_folder(count,phase,height)
    representative={(1,0):'m02-21',(1,1):'m02-28',(2,0):'m02-41',(2,1):'m02-26'}[count,phase]
    if height==7:
        representative={(1,0):'m02-01',(1,1):'m02-14',(2,0):'m02-39',(2,1):'m02-18'}[count,phase]
    pads.mkdir(exist_ok=True)
    with (pads/'access.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if height==7:
            geometry=read(base/'candidate-3/gate-order.json')
            for role in ('gds','source','original','physical','lvsDatabase'):
                checked(geometry[role])
            if not (pads/'run/pv_summary.json').is_file():
                subprocess.run(['klayout','-b','-r',base/('phase1-extension.py' if phase else 'windows.py'),'-rd','pin_phase='+str(phase),
                                '-rd','window_count='+str(count),'-rd','layout_dir='+str(pads)],check=True)
                subprocess.run([sys.executable,base/'check.py',pads],check=True)
        else:
            prepare_explicit_pins(base,pads,phase,count)
        subprocess.run(['klayout', '-b', '-r', shared/'phase-one-readback.py','-rd','layout_dir='+str(pads),'-rd','sample_point='+representative], check=True)
        if not (pads/'route.json').is_file():
            if not (pads/'physical.json').is_file():
                subprocess.run([sys.executable, shared/'export-route.py',pads], check=True)
            router = Path(__file__).with_name('m02_7t_fold_inverter_route.py')
            subprocess.run([sys.executable, router, campaign, pads], check=True)
        verify_route(pads,variables)
    if not (measure or publish):
        return
    with (pads/(point+'.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        from m02_7t_fold_inverter_measure import measure as characterize
        characterize(campaign, point, 'NAND2', composed_root=pads)
        if publish:
            from m02_7t_fold_inverter_publish import publish as publish_cell
            publish_cell(campaign, point, 'NAND2', composed_root=pads)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('--measure', action='store_true')
    parser.add_argument('--publish', action='store_true')
    parser.add_argument('--point',default='m02-28')
    args = parser.parse_args()
    run(args.campaign.resolve(), args.measure, args.publish, args.point)
