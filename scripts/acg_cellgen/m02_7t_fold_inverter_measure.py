"""Measure a folded 7T inverter at its sampled threshold from its routed layout."""
from contextlib import contextmanager
from pathlib import Path
from m02_7t_fold_inverter import access_directory
import fcntl
import os
import subprocess
import math
from tempfile import mkdtemp
import re
import runpy
import sys

import model_variant
from m02_7t_dff_catalog import read, load, ref
from m02_ibex_finish_from_floorplan import checked, save


def check_dff_hold_intervals(rows, observations):
    """Each pair of directed samples permits only the required Q transition."""
    from bisect import bisect_left
    times = [row[0] for row in rows]
    # Use the same nearest waveform samples as the directed voltage checks.
    indices = []
    for observation in observations:
        target = observation['timeNs'] * 1e-9
        i = bisect_left(times, target)
        indices.append(min(range(max(0,i-1), min(len(rows),i+1)),
                           key=lambda j: abs(times[j]-target)))
    indices.append(len(rows)-1)
    expected = [item['expectedQ'] for item in observations]
    expected.append(expected[-1])
    for i, (start, end) in enumerate(zip(indices, indices[1:])):
        levels = [row[1] >= 0.9 for row in rows[start:end+1]]
        transitions = sum(a != b for a, b in zip(levels, levels[1:]))
        if transitions != int(expected[i] != expected[i+1]):
            raise ValueError(f'Unexpected DFF output transitions after {observations[i]["timeNs"]} ns')


def checked_sequential_model(receipt):
    entry = checked(receipt['model'])
    manifest_path = checked(receipt['modelManifest'])
    manifest = read(manifest_path)
    if entry != manifest_path.parent / model_variant.ENTRY:
        raise ValueError('Sequential model entry and manifest belong to different directories')
    if 'variables' in receipt:
        variables = receipt['variables']
    else:
        source = load(receipt['source'])
        if (source['point'] != receipt['point'] or source['modelManifest'] != receipt['modelManifest']
                or source['model'] != receipt['model']):
            raise ValueError('Sequential schematic model differs from its sampled source')
        variables = source['variables']
    if manifest['scale'] != str(variables['vth0Scale']) or manifest['binCount'] != 180:
        raise ValueError('Sequential model differs from sampled threshold')
    bindings = {}
    for item in manifest['files']:
        name = str(model_variant.safe_name(item['path']))
        bindings[name] = checked(dict(path=str(entry.parent / name), sha256=item['sha256']))
    includes = {match.group(1) for line in entry.read_text().splitlines()
                if (match := model_variant.INCLUDE.fullmatch(line))}
    if (bindings.get(model_variant.ENTRY) != entry or model_variant.TARGET not in includes
            or not includes.issubset(bindings)):
        raise ValueError('Sequential model manifest is missing a required file')
    return entry


def check_latch_function(folder, receipt, function='LATCH_N', *, schematic=False, timeout_seconds=240):
    from m02_7t_latch_measure_v1 import TEMPLATE, waveform
    from functional_sequential import pwl
    config=read(TEMPLATE)
    simulator=checked(config['bindings']['simulator'])
    startup=checked(config['ngspiceStartup'])
    model=checked_sequential_model(receipt)
    netlist=checked(receipt['netlist'])
    data=pwl(0,[(5,1),(15,0),(35,1)])
    gate=pwl(0,[(10,1),(20,0),(30,1),(40,0)])
    instance=' '.join(['Xdut',*receipt['ports'],receipt['master']])
    if function not in ('LATCH_N','DFF_RESET','DFF_SET'):
        raise ValueError('Unknown sequential function '+function)
    label='schematic' if schematic else 'post-layout'
    circuit=f"""* Sampled {label} negative-enable latch
.lib "{model}" tt
.include "{netlist}"
.temp 25
VDD VDD 0 1.8
VSS VSS 0 0
VD D 0 {data}
VG GATE_N 0 {gate}
{instance}
Cload Q 0 10f
.control
set wr_singlescale
set wr_vecnames
tran 20p 45n 0 20p
wrdata trace.dat v(Q) v(D) v(GATE_N) i(VDD)
quit
.endc
.end
"""
    stimulus_file='schematic-latch.json' if schematic else 'extracted-latch.json'
    sample_plan=[(4,0,0,0),(9,1,1,0),(19,1,0,1),(24,0,0,0),(39,0,1,1),(44,1,1,0)]
    end_ns=45
    if function in ('DFF_RESET','DFF_SET'):
        forced=int(function=='DFF_SET')
        other=1-forced
        control_pin='SN' if forced else 'RN'
        stimulus_file='schematic-dff.json' if schematic else 'extracted-dff.json'
        clock=pwl(0,[(10,1),(20,0),(30,1),(40,0),(50,1),(60,0),(70,1)])
        data=pwl(other,[(14,forced),(34,other)])
        control=pwl(0,[(5,1),(54,0),(58,1)])
        end_ns=75
        circuit=f"""* Sampled {label} {function}
.lib "{model}" tt
.include "{netlist}"
.temp 25
VDD VDD 0 1.8
VSS VSS 0 0
VD D 0 {data}
VC CLK 0 {clock}
VA {control_pin} 0 {control}
{instance}
Cload Q 0 10f
.control
set wr_singlescale
set wr_vecnames
tran 20p 75n 0 20p
wrdata trace.dat v(Q) v(D) v(CLK) v({control_pin})
quit
.endc
.end
"""
        sample_plan=[(4,forced,other,0,0),(9,forced,other,0,1),(13,other,other,1,1),
                     (18,other,forced,1,1),(24,other,forced,0,1),(33,forced,forced,1,1),
                     (38,forced,other,1,1),(44,forced,other,0,1),(53,other,other,1,1),
                     (57,forced,other,1,0),(59,forced,other,1,1),(65,forced,other,0,1),
                     (74,other,other,1,1)]
    saved=folder/'functional.json'
    binding={'schematic' if schematic else 'extraction':ref(folder/stimulus_file),'simulator':ref(simulator),'startup':ref(startup)}
    if saved.exists():
        prior=read(saved)
        if prior['inputs']!=binding or checked(prior['deck']).read_text()!=circuit:
            raise ValueError(f'Stored {function} simulation differs from the sampled inputs')
        trace=checked(prior['trace'])
    else:
        work=Path(mkdtemp(prefix='functional-',dir=folder))
        (work/'spinit').write_bytes(startup.read_bytes())
        (work/'test.cir').write_text(circuit)
        with (work/'simulation.log').open('w') as stream:
            subprocess.run([simulator,'-b','test.cir'],cwd=work,env=dict(os.environ,HOME=str(work),
                           SPICE_SCRIPTS=str(work),OMP_NUM_THREADS='1'),check=True,timeout=timeout_seconds,
                           stdout=stream,stderr=subprocess.STDOUT)
        trace=work/'trace.dat'
    expected_columns = ['time','v(Q)','v(D)']
    if function == 'LATCH_N':
        expected_columns += ['v(GATE_N)','i(VDD)']
    else:
        expected_columns += ['v(CLK)',f'v({control_pin})']
    with trace.open() as stream:
        if stream.readline().split() != expected_columns:
            raise ValueError(f'{function} waveform columns differ from the measured signals')
    rows=waveform(trace)
    if rows[-1][0]<(end_ns-0.01)*1e-9 or not all(all(map(math.isfinite,r)) and (i==0 or r[0]>rows[i-1][0])
                                        for i,r in enumerate(rows)):
        raise ValueError(f'Incomplete {function} waveform')
    observations=[]
    for ns,*bits in sample_plan:
        t,*signals=min(rows,key=lambda r:abs(r[0]-ns*1e-9))
        if abs(t-ns*1e-9)>20.1e-12 or not all((v>=1.26 if bit else v<=0.54)
                                               for v,bit in zip(signals,bits)):
            raise ValueError(f'{function} functional check failed at {ns} ns: {signals}, expected {bits}')
        observation=dict(timeNs=ns,expectedQ=bits[0],observedQ=signals[0],data=signals[1])
        if function=='LATCH_N':
            observation['gate']=signals[2]
        else:
            observation.update(clock=signals[2],control=signals[3])
        observations.append(observation)
    if function in ('DFF_RESET','DFF_SET'):
        check_dff_hold_intervals(rows, observations)
    result=dict(inputs=binding,deck=ref(trace.with_name('test.cir')),trace=ref(trace),samples=observations)
    if saved.exists() and prior!=result: raise ValueError(f'{function} observations differ from the stored waveform')
    if not saved.exists(): save(saved,result)


def measure_latch_leakage(folder):
    source = folder / 'extracted-latch.json'
    extracted = read(source)
    check_latch_function(folder, extracted)
    output = folder / 'leakage'
    inputs = output / 'inputs'
    directed = inputs / 'directed-function'
    directed.mkdir(parents=True, exist_ok=True)
    with (output / 'prepare.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for location, data in [
                (inputs / 'receipt.json', dict(extracted, source=ref(source))),
                (directed / 'receipt.json', dict(master=extracted['master'], passed=True,
                    input=extracted['netlist'], model=extracted['model'], functional=ref(folder/'functional.json')))]:
            if location.exists():
                if read(location) != data:
                    raise ValueError('Archived leakage inputs differ from routed latch')
            else:
                save(location, data)
        measurements = output / 'measurements'
        worker = [sys.executable, Path(__file__).with_name('m02_routed_latch_leakage.py'),
                  inputs/'receipt.json', measurements]
        nine_track = extracted['variables']['cell_height_tracks'] == 9
        if nine_track:
            worker.append('--nine-track')
        from m02_latch_settling_retry import settling_rejection
        recovery = None if nine_track else settling_rejection(folder)
        completed = None if recovery else subprocess.run(worker,stderr=subprocess.PIPE,text=True)
        if completed and completed.returncode and not nine_track:
            recovery = settling_rejection(folder)
        if recovery:
            save(output/'settling-rejection.json',recovery)
            subprocess.run([*worker[:-1],output/'measurements-801ns','--nine-track'],check=True)
            save(output/'receipt.json',latch_leakage_readback(folder))
            return
        if completed.stderr:
            print(completed.stderr,end='',file=sys.stderr)
        if not nine_track and completed.returncode and completed.stderr.rstrip().endswith('ValueError: quiet windows disagree'):
            from m02_sample_routed_latch_leakage import quiet_window_readback
            rejection = quiet_window_readback(measurements)
            save(output/'rejected-windows.json',dict(inputs=ref(measurements/'inputs.json'),**rejection))
        else:
            completed.check_returncode()
            save(output / 'receipt.json', latch_leakage_readback(folder))
            return

    # The finer-step replay acquires the same lock and checks the original rejection.
    from m02_sample_routed_latch_leakage import diagnose_folded_step
    diagnose_folded_step(folder, output/'rejected-windows.json', collect_states=True)
    save(output/'receipt.json', latch_leakage_readback(folder))


def latch_leakage_readback(folder):
    from m02_7t_latch_leakage_crosscheck import STATES
    from sequential_latch_promotion_v1 import leakage_value
    extracted = read(folder/'extracted-latch.json')
    root = folder/'leakage'
    from m02_latch_settling_retry import active_measurements
    measurements = active_measurements(folder)
    inputs = read(measurements/'inputs.json')
    if measurements.name == 'measurements-801ns':
        policy = Path(__file__).resolve().parents[2]/'evidence/acg-m02-9t-latch-coordinate-v1/settling-801ns-v1'
        if (inputs['lock']['sha256'] != '24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6'
                or inputs['protocol'] != ref(policy/'m02_7t_latch_leakage.py')):
            raise ValueError('Unexpected extended leakage protocol')
    source = load(inputs['extraction'])
    function = load(inputs['function'])
    if (source != dict(extracted, source=ref(folder/'extracted-latch.json'))
            or function != dict(master=extracted['master'], passed=True, input=extracted['netlist'],
                                model=extracted['model'], functional=ref(folder/'functional.json'))):
        raise ValueError('Leakage inputs belong to another sampled latch')
    resolved = root/'resolved-leakage.json'
    if resolved.is_file():
        from m02_sample_routed_latch_leakage import quiet_window_readback, resolved_state_collection
        failure = root/'rejected-windows.json'
        rejected = quiet_window_readback(measurements)
        if (read(failure) != dict(inputs=ref(measurements/'inputs.json'), **rejected)
                or inputs['lock']['sha256'] != '54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed'
                or (measurements/'model.sp').read_text() != '.lib "'+str(checked(extracted['model']))+'" tt\n'):
            raise ValueError('Folded leakage recovery differs from the original rejection or model')
        collection = resolved_state_collection(root, failure, rejected['state'], store=False)
        return dict(point=extracted['point'], extraction=ref(folder/'extracted-latch.json'),
                    function=ref(folder/'functional.json'), model=extracted['modelManifest'],
                    measurements=collection, replay=ref(root/'state-domain-readback.json'))
    pairs = read(measurements/'leakage.json')
    replay = read(measurements/'replay.json')
    if (set(pairs) != set(STATES) or replay['gds'] != extracted['gds']
            or replay['pex'] != extracted['netlist']
            or checked(replay['model']).read_text() != '.lib "'+str(checked(extracted['model']))+'" tt\n'):
        raise ValueError('Leakage readback differs from measured latch inputs')
    watts = {}
    for state in STATES:
        report = load(pairs[state]['report'])
        if report['inputs'] != inputs or report['model'] != replay['model']:
            raise ValueError('Leakage comparison belongs to another acquisition')
        watts[state] = leakage_value(pairs[state], state)
    if replay['watts'] != watts:
        raise ValueError('Leakage readback differs from measured quiet states')
    return dict(point=extracted['point'], extraction=ref(folder/'extracted-latch.json'),
                function=ref(folder/'functional.json'), model=extracted['modelManifest'],
                measurements=ref(measurements/'leakage.json'), replay=ref(measurements/'replay.json'))


def verify_buffer_layout_point(design_file, plan, physical, point):
    samples = {row['pointId']:row['variables'] for row in read(design_file)['points']}
    layout_point = plan['point']
    source = samples.get(layout_point)
    target = samples.get(point)
    if (not source or not target or plan['design'] != ref(design_file)
            or physical['point'] != layout_point or plan['variables'] != source
            or source != dict(target, vth0Scale=source['vth0Scale'])
            or target['tx_arrangement'] != 'interdigit' or target['cell_height_tracks'] != 9
            or plan['phase'] != target['pin_offset_phase'] or plan['count'] != target['pin_access_count']):
        raise ValueError('Buffer access layout does not match the requested sample geometry')
    return layout_point


def verify_derived_inverter(root,designfile,design,v,route,physical,plan):
    original=load(plan['inverter'])
    donor=load(original['route'])
    donor_plan=load(donor['plan'])
    donor_dir=checked(original['route']).parent
    pad=read(donor_dir/'pad-readback.json')
    layout_point=donor['point']
    geometry,=[r['variables'] for r in design['points'] if r['pointId']==layout_point]
    abstract=load(physical['lefEvidence'])
    if (plan['inverter']!=ref(root.parent/'physical.json') or plan['donor']!=donor['plan']
            or not original['physicalPass'] or original['summary']!=physical['pv'] or original['gds']!=physical['gds']
            or plan['master']!=load(physical['pv'])['layout_topcell'] or route['source']!=ref(root/'physical.json')
            or plan['point']!=layout_point or plan['design']!=ref(designfile) or plan['variables']!=geometry
            or geometry!=dict(v,vth0Scale=geometry['vth0Scale']) or v['tx_arrangement']!='interdigit'
            or plan['count']!=v['pin_access_count'] or plan['phase']!=v['pin_offset_phase']
            or pad['point']!=layout_point or pad['orders']!=['ABAB','AABBAABB']
            or pad['pvSha256']!=donor['pv']['sha256'] or pad['gdsSha256']!=donor['gds']['sha256']
            or plan['selected']!={p:donor_plan['selected'][p] for p in ('A','Y')}
            or abstract['gdsSha256']!=physical['gds']['sha256'] or abstract['lefSha256']!=physical['lef']['sha256']
            or abstract['siteHeightNm']!=300*v['cell_height_tracks']):
        raise ValueError('Derived inverter differs from sampled NAND geometry or verified route')
    from m02_interdigit_composed_access import verify_contact_cases
    centers={pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()}
    if route['coveredCentersNm']!=centers:
        raise ValueError('Inverter contact coverage differs from the sampled positions')
    verify_contact_cases(route,centers,plan['count'])
    return layout_point, donor_dir


def measure(campaign,point,function='INV',check_function=False,*,composed_root=None,buffer_root=None,tie_root=None,inverter_root=None):
    root=inverter_root or tie_root or buffer_root or composed_root or access_directory(campaign,point,function)
    designfile=campaign/'sampled-cell-identities.json'
    design=read(designfile)
    row,=[r for r in design['points'] if r['pointId']==point]
    v=row['variables']
    routefile=root/'route.json'
    route=read(routefile)
    physical=load(route['source'])
    plan=load(physical['plan'])
    centers={pin:sorted([x,y] for x,y,_ in pads) for pin,pads in plan['selected'].items()}
    layout_point=point
    if inverter_root is not None:
        if function!='INV':
            raise ValueError('Expected an inverter measurement')
        layout_point,donor_dir=verify_derived_inverter(root,designfile,design,v,route,physical,plan)
    elif tie_root is not None:
        pin = function[3:]
        if composed_root or buffer_root or function not in ('TIEHI','TIELO'):
            raise ValueError('Unexpected interdigit tie measurement')
        original = load(plan['constant'])
        donor = load(original['route'])
        donor_plan = load(donor['plan'])
        if 'bufferPair' in donor_plan:
            from m02_interdigit_buffer_pair import verify_pair
            donor_root=checked(original['route']).parent
            layout_point=verify_pair(donor_root,designfile,design,v,read(donor_root/'route.json'),donor,donor_plan)
        else:
            layout_point = verify_buffer_layout_point(designfile,donor_plan,donor,point)
        if (not original['physicalPass'] or original['gds']!=physical['gds'] or original['summary']!=physical['pv']
                or route['source']!=ref(root/'physical.json') or plan['donor']!=donor['plan']
                or plan['constant']!=ref(root.parent/'physical.json')
                or plan['point']!=layout_point or plan['variables']!=donor_plan['variables']
                or plan['count']!=v['pin_access_count'] or plan['phase']!=v['pin_offset_phase']
                or plan['selected']!={pin:donor_plan['selected']['Y']} or plan['master']!=load(physical['pv'])['topcell']
                or load(physical['lefEvidence'])['pinWindows']['counts']!={pin:plan['count']}
                or load(physical['lefEvidence'])['lefSha256']!=physical['lef']['sha256']
                or load(physical['lefEvidence'])['gdsSha256']!=physical['gds']['sha256']):
            raise ValueError('Interdigit tie route differs from verified sample geometry')
    elif buffer_root is not None and 'bufferPair' in plan:
        if composed_root or function!='BUF': raise ValueError('Expected the sampled buffer pair')
        from m02_interdigit_buffer_pair import verify_pair
        layout_point=verify_pair(root,designfile,design,v,route,physical,plan)
    elif buffer_root is not None:
        if composed_root or function!='BUF' or (v['cell_height_tracks'],v['tx_arrangement'])!=(9,'interdigit'):
            raise ValueError('Expected an isolated 9T interdigit buffer')
        proof=load(physical['lefEvidence'])
        pv=load(physical['pv'])
        layout_point = verify_buffer_layout_point(designfile, plan, physical, point)
        if (route['source']!=ref(root/'physical.json')
                or proof['gdsSha256']!=physical['gds']['sha256'] or proof['lefSha256']!=physical['lef']['sha256']
                or proof['pinWindows']['sha256']!=physical['windows']['sha256']
                or proof['pinWindows']['counts']!={p:plan['count'] for p in ('A','Y')}
                or pv['gds_hash']!='sha256:'+physical['gds']['sha256']
                or pv['source_netlist_hash']!='sha256:'+plan['source']['netlist']['sha256']
                or not pv['lvs']['pass'] or [d['marker_count'] for d in pv['drc']['decks']]!=[0,0]):
            raise ValueError('Verified buffer differs from the sampled point or final layout')
    elif composed_root is None:
        if (v['cell_height_tracks']!=7 or v['tx_arrangement']!='fold' or plan['variables']!=v
                or plan['point']!=point or plan['design']!=ref(designfile)):
            raise ValueError('Folded layout differs from the sampled design')
    else:
        pad=read(root/'pad-readback.json')
        layout_point=pad['point']
        geometry,=[r['variables'] for r in design['points'] if r['pointId']==layout_point]
        if ({k:v for k,v in geometry.items() if k!='vth0Scale'}!={k:value for k,value in v.items() if k!='vth0Scale'}
                or function!='NAND2' or v['cell_height_tracks'] not in (7,9) or v['tx_arrangement']!='interdigit'
                or load(physical['lefEvidence'])['siteHeightNm']!=300*v['cell_height_tracks']
                or plan['count']!=v['pin_access_count'] or v['pin_offset_phase'] not in (0,1)
                or pad['orders']!=['ABAB','AABBAABB'] or pad['gdsSha256']!=physical['gds']['sha256']
                or pad['pvSha256']!=physical['pv']['sha256'] or centers!={p:(xy if plan['count']==2 else [xy]) for p,xy in pad['centersNm'].items()}):
            raise ValueError('Composed NAND2 differs from the sampled design')
    if physical['point']!=layout_point or route['coveredCentersNm']!=centers or not load(physical['pv'])['pass']:
        raise ValueError('Routed layout differs from this sampled point')
    if set(route['cases'])!={f'window-{i+1}' for i in range(plan['count'])}: raise ValueError('Incomplete window coverage')
    for i in range(plan['count']):
        case=route['cases'][f'window-{i+1}']
        native=load(case['nativeSelection'])
        for pin,positions in centers.items():
            if native['selected'][pin]!=positions[i] or positions[i] not in native['native'][pin]:
                raise ValueError('Missing native contact')
        for key in ('layout','database','route','drc','connectivity'):
            checked(case[key])
        for control in case['openChecks']: checked(control)
    ports=['A','B','Y','VDD','VSS'] if function=='NAND2' else ['A','Y','VDD','VSS']
    static=function in ('TIEHI','TIELO')
    if function=='LATCH_N': ports=['D','GATE_N','Q','VDD','VSS']
    if function in ('DFF_RESET','DFF_SET'):
        ports=['CLK','D','RN' if function=='DFF_RESET' else 'SN','Q','VDD','VSS']
    if static: ports=[function[3:],'VDD','VSS']
    if set(centers)!=set(ports)-{'VDD','VSS'}: raise ValueError('Unexpected routed signal ports')
    metric_count=20 if function=='NAND2' else 10
    if static: metric_count=1
    stage=runpy.run_path(str(campaign/'m02-30-dual-nand-v1/characterize.py'))['stage']
    entry,=[c for c in load(design['catalog'])['cells'] if c['height']==v['cell_height_tracks'] and c['function']==function]
    config=load(entry['config'])
    runtime=config['charRuntime']
    master,=re.findall(r'^MACRO (\w+)$',checked(physical['lef']).read_text(),re.M)
    checked(physical['gds'])
    workspace=root
    full_pair=buffer_root is not None and 'bufferPair' in plan
    if inverter_root:
        from m02_interdigit_composed_access import derived_inverter_workspace
        workspace=derived_inverter_workspace(root,v,point)
    if full_pair or workspace!=root:
        from m02_interdigit_buffer_pair import bind_pair_extraction
        bind_pair_extraction(campaign,runtime)
        workspace=root/'kpex-full-rc-v1'
        workspace.mkdir(exist_ok=True)
    if composed_root:
        from m02_interdigit_composed_access import electrical_workspace, bind_composed_extraction
        workspace=electrical_workspace(root,v,point)
        if workspace!=root:
            workspace.mkdir(exist_ok=True)
            bind_composed_extraction(campaign,runtime)
    if inverter_root:
        from m02_interdigit_composed_access import electrical_workspace, bind_composed_extraction
        donor_workspace=electrical_workspace(donor_dir,v,point)
        if donor_workspace!=donor_dir:
            bind_composed_extraction(campaign,runtime)
    pex=load(runtime['pexTemplate'])
    pex.update(cell=master,ports=ports,substrateNet='VSS',gds=physical['gds'])
    out=workspace/'electrical'
    out.mkdir(exist_ok=True)
    # Points that reuse the exact GDS binding can share the extracted circuit.
    layout_dir=root if composed_root or buffer_root or tie_root or inverter_root else checked(physical['gds']).parent.parent
    if layout_dir.parent!=root.parent or (composed_root and checked(physical['gds']).parent!=root): raise ValueError('Unexpected geometry source directory')
    pex_root=out if composed_root or full_pair else layout_dir/'electrical'
    if tie_root is not None or inverter_root is not None:
        pex_root=out if workspace!=root else root.parent/'electrical'
    pex_root.mkdir(exist_ok=True)
    with (pex_root/'pex.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        timeout=300 if function in ('DFF_RESET','DFF_SET') else 120
        evidence=stage(pex_root,'pex',pex,runtime['pexInterpreter'],runtime['pexDriver'],'extraction-evidence.json',timeout)
    extracted=ref(evidence.parent/'extracted.rc.spice')
    ev=read(evidence)
    if (workspace!=root or (inverter_root and donor_workspace!=donor_dir)) and ev.get('capacitanceReduction')!={'mode':'retain-all','minimumFf':0.0}:
        raise ValueError('Full-RC extraction did not retain small capacitances')
    if ev['status']!='PASS' or ev['gdsSha256']!=physical['gds']['sha256'] or ev['extractedNetlistSha256']!=extracted['sha256']:
        raise ValueError('Extraction differs from geometry')
    folder=out/point
    folder.mkdir(exist_ok=True)
    assets=config['assets']
    source=checked(assets['modelEntry'])
    model=folder/'model'
    scale=str(v['vth0Scale'])
    if ref(Path(model_variant.__file__))['sha256']!=assets['modelVariant']['sha256']:
        raise ValueError('Model writer differs')
    if not model.exists():
        model_variant.create(source.parent,checked(assets['modelInventory']),assets['modelInventory']['sha256'],scale,model)
    manifest=model/'variant-manifest.json'
    variant=read(manifest)
    if variant['scale']!=scale or variant['sourceInventorySha256']!=assets['modelInventory']['sha256']:
        raise ValueError('Wrong model variation')
    models=[ref(checked(dict(path=str(model/r['path']),sha256=r['sha256']))) for r in variant['files']]
    if function in ('LATCH_N','DFF_RESET','DFF_SET'):
        from dff_producer import netlist_ports
        extracted_ports=netlist_ports(checked(extracted),master)
        if (set(extracted_ports)!=set(ports) or len(extracted_ports)!=len(ports)
                or not ev['parasiticsIncluded'] or ev['extractionScope']!='parasitic-rc'):
            raise ValueError('Incomplete sequential RC extraction')
        receipt=dict(point=point,variables=v,design=ref(designfile),route=ref(routefile),master=master,
                     gds=physical['gds'],netlist=extracted,ports=extracted_ports,extraction=ref(evidence),
                     modelManifest=ref(manifest),model=ref(model/source.name),models=models)
        filename='extracted-latch.json' if function=='LATCH_N' else 'extracted-dff.json'
        save(folder/filename,receipt)
        if check_function: check_latch_function(folder,receipt,function)
        return
    char=load(runtime['bridgeTemplate'])
    char.update(extractedNetlist=extracted,extractionEvidence=ref(evidence),gds=physical['gds'])
    scan=char['scanLibcharConfig']
    scan.update(lef=physical['lef'],modelEntry=ref(model/source.name),models=models)
    cell,=scan['cells']
    cell.update(name=master,netlist=extracted)
    char_timeout=1800 if workspace!=root else 600
    result=stage(folder,'char',char,runtime['charInterpreter'],runtime['staticChar' if static else 'charBridge'],'result.json',char_timeout)
    data=read(result)
    kpi=data['kpi_snapshot']
    if not data['accepted'] or data['code']!='PASS' or len(kpi['directMetrics'])!=metric_count or kpi['directMetrics'].keys()!=kpi['libcharxMetrics'].keys():
        raise ValueError('Missing paired measurements: '+function)
    receipt=dict(point=point,variables=v,design=ref(designfile),route=ref(routefile),
         model=ref(manifest),extraction=ref(evidence),result=ref(result),pairedMetrics=metric_count,
         liberties=[ref(result.parent/f) for f in ('direct-characterized.lib','libcharx/characterized.lib')])
    if static:
        from m02_replay_static_ties import verify_static
        receipt['static']=verify_static(ref(result),data['artifacts']['scanLibcharLiberty'],master)
    destination=folder/'receipt.json'
    if destination.exists():
        if read(destination)!=receipt:
            raise ValueError('Existing point receipt differs from revalidated measurements')
    else:
        save(destination,receipt)


@contextmanager
def sampled_measurement_lock(layout, point):
    if not re.fullmatch(r'm02-[0-9]{2}',point):
        raise ValueError('Expected a sampled M02 point')
    # Older workers own this lock exclusively. The shared extraction has its own lock.
    with (layout/'measurement.lock').open('a') as legacy:
        fcntl.flock(legacy,fcntl.LOCK_SH)
        with (layout/(point+'-measurement.lock')).open('a') as sample:
            fcntl.flock(sample,fcntl.LOCK_EX)
            yield


def run_measurement(campaign,point,function='INV',check_function=False):
    from m02_7t_fold_inverter import ensure_routed
    root=ensure_routed(campaign,point,function,measure_routed=True)
    with (root/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        measure(campaign,point,function,check_function)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('point')
    parser.add_argument('--cell',choices=('INV','NAND2','BUF','TIEHI','TIELO','LATCH_N','DFF_RESET','DFF_SET'),default='INV')
    parser.add_argument('--check-function',action='store_true')
    parser.add_argument('--interdigit-inverter',type=Path,help='Verified route for the NAND-derived inverter')
    parser.add_argument('--interdigit-tie',type=Path,help='Verified windowed tie route directory')
    parser.add_argument('--timing',action='store_true')
    parser.add_argument('--leakage',action='store_true')
    parser.add_argument('--diagnose-step',type=Path,help='Replay a rejected folded leakage state at 20 ps')
    args=parser.parse_args()
    if args.interdigit_inverter:
        if args.cell!='INV' or any((args.interdigit_tie,args.check_function,args.timing,args.leakage,args.diagnose_step)):
            parser.error('--interdigit-inverter requires an INV measurement')
        root=args.interdigit_inverter.resolve(strict=True)
        with sampled_measurement_lock(root,args.point):
            measure(args.campaign.resolve(),args.point,inverter_root=root)
        raise SystemExit(0)
    if args.interdigit_tie:
        if args.cell not in ('TIEHI','TIELO') or args.check_function or args.timing or args.leakage or args.diagnose_step:
            parser.error('--interdigit-tie requires a static constant cell')
        root=args.interdigit_tie.resolve(strict=True)
        with (root/'measurement.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            measure(args.campaign.resolve(),args.point,args.cell,tie_root=root)
        raise SystemExit(0)
    if args.diagnose_step:
        if args.cell!='LATCH_N' or not args.leakage:
            parser.error('--diagnose-step requires folded latch leakage')
        from m02_sample_routed_latch_leakage import diagnose_folded_step
        folder=access_directory(args.campaign.resolve(),args.point,args.cell)/'electrical'/args.point
        diagnose_folded_step(folder,args.diagnose_step.resolve(strict=True))
        raise SystemExit(0)
    if args.check_function and args.cell not in ('LATCH_N','DFF_RESET','DFF_SET'): parser.error('Functional checks require a sequential cell')
    if (args.timing or args.leakage) and args.cell!='LATCH_N': parser.error('Functional, timing and leakage measurements require a latch')
    run_measurement(args.campaign.resolve(),args.point,args.cell,args.check_function or args.timing or args.leakage)
    if args.timing:
        folder=access_directory(args.campaign.resolve(),args.point,args.cell)/'electrical'/args.point
        subprocess.run([sys.executable,Path(__file__).with_name('m02_sample_routed_latch_timing.py'),args.point,
                        folder/'functional.json',folder/'timing'],check=True)
    if args.leakage:
        measure_latch_leakage(access_directory(args.campaign.resolve(),args.point,args.cell)/'electrical'/args.point)
