"""Measure the routed latch timing arcs using the sampled point's published physical inputs."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import re
import subprocess
import sys

import m02_7t_latch_timing_crosscheck as timing
from m02_dual_sequential_layout import attempt
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_routed_latch_evidence import check_deck, netlist_ports
from m02_sample_routed_sequential import drivers
from sequential_latch_capacitance_v1 import difference, require

SOURCE = drivers/'electrical-seq-v4/research_hierarchical_latch/timing-routed-v1/timing-domain.json'


def materialize(path, text):
    if path.exists():
        require(path.read_text()==text, 'Existing input differs: '+str(path))
    else:
        path.write_text(text)


def bind_extraction(text, template_netlist, function, prefix, pins, template_master=None):
    if function['input']!=template_netlist:
        master=function['master']
        old_master=template_master or master
        old_ports=netlist_ports(checked(template_netlist),old_master)
        new_ports=netlist_ports(checked(function['input']),master)
        before=' '.join([prefix,*[pins[p] for p in old_ports],old_master])
        after=' '.join([prefix,*[pins[p] for p in new_ports],master])
        require(text.splitlines().count(before)==1 and text.count('"'+template_netlist['path']+'"')==1,
                'Unexpected archived test circuit')
        text=text.replace(before,after).replace('"'+template_netlist['path']+'"','"'+function['input']['path']+'"')
    return text


def selected(point, publication):
    handoff = read(publication)
    design = ref(drivers.parent/'sampled-cell-identities.json')
    row, = [p for p in load(design)['points'] if p['pointId']==point]
    variables = row['variables']
    geometry = tuple(variables[k] for k in ('cell_height_tracks','tx_arrangement','pin_access_count','pin_offset_phase'))
    domain = read(SOURCE)
    sweep = load(domain['sweep'])
    if variables['tx_arrangement']=='interdigit':
        from m02_7t_fold_inverter_measure import check_latch_function
        from m02_campaign_workflow import index
        extraction=publication.with_name('extracted-latch.json')
        require(publication.name=='functional.json' and publication.parent.name==point
                and handoff.get('inputs',{}).get('extraction')==ref(extraction),'Wrong interdigit functional source')
        sample=read(extraction)
        verified=checked(sample['physical'])
        require(publication==verified.parent/'electrical'/point/'functional.json','Wrong interdigit electrical directory')
        pv=read(verified)
        original_pv=pv
        contact_route=None
        if verified.parent.parent.name=='contact-access':
            contact=read(publication.parent/'contact-route.json')
            receipt=load(contact['access'])
            contact_route=receipt['route']
            route=load(contact_route)
            view=load(route['source'])
            base=verified.parent.parent/'request.json'
            source=read(base)['sourceProvenance']
            original_pv=load(source['physical'])
            require(contact['publication']==ref(publication) and ref(base) in receipt['inputs']
                    and ref(verified) in receipt['inputs'] and view['pv']==pv['summary']
                    and view['gds']==pv['gds'] and source['point']==point and source['design']==design
                    and source['variables']==variables and original_pv['source']==pv['source']
                    and read(base)['gds']==original_pv['gds'] and original_pv['physicalPass'],
                    'Latch contact route differs from the sampled original or final layout')
            for case in route['cases'].values():
                for role, item in case.items():
                    for artifact in item if role=='openChecks' else [item]:
                        checked(artifact)
        geometry_file=checked(original_pv['route'])
        geometry=read(geometry_file)
        work=geometry_file.parent.parent
        layout=read(work/'detailed-route.json')
        row=index(checked(design),drivers.parent,selected_point=point)[point]
        inv=row['interdigitInverter']['route']
        parent=checked(inv).parent
        bounds=load(layout['bounds'])
        layout_root=parent/'latch-layout'
        native_layout=work.parent==layout_root
        if work.match('attempt-*/verified-feedback-*') and work.parent.parent==layout_root:
            bridge=layout['recipe']['bridgeInputs']
            native_layout=(ref(work.parent/'rejected-route.json') in bridge
                           and ref(work.parent/'routed.def') in bridge
                           and all(checked(item).is_file() for item in bridge))
        require(native_layout and layout['parentRoutes']['inv']==inv
                and not bounds['outside'] and bounds['database']==layout['database']
                and not checked(layout['drc']).stat().st_size and not geometry['diagnostic']
                and geometry['routingMarkers']==0 and geometry['gds']==original_pv['gds']
                and pv['physicalPass'] and pv['lvsPass'] and not pv['markersByRule'],
                'Unverified sampled sequential geometry')
        schematic=read(parent/'latch-source'/point/'schematic-latch.json')
        require(sample['model']==schematic['model'] and sample['modelManifest']==schematic['modelManifest']
                and layout['sourceSha256']==schematic['reference']['sha256'],'Timing model differs from the point schematic')
        ev=load(sample['extraction'])
        require(sample['physical']==ref(verified) and sample['gds']==pv['gds']
                and sample['master']==load(pv['summary'])['topcell']
                and sample['point']==point and sample['variables']==variables and sample['design']==design
                and ev['status']=='PASS' and ev['parasiticsIncluded'] and ev['extractionScope']=='parasitic-rc'
                and ev['gdsSha256']==pv['gds']['sha256'] and ev['extractedNetlistSha256']==sample['netlist']['sha256'],
                'Interdigit timing inputs differ from verified sample')
        check_latch_function(publication.parent,sample)
        manifest=load(sample['modelManifest'])
        entry=checked(sample['model'])
        models=[dict(path=str(entry.parent/item['path']),sha256=item['sha256']) for item in manifest['files']]
        function=dict(sample,input=sample['netlist'],models=models,passed=True)
        if contact_route:
            function['route']=contact_route
        handoff=function
        sweep=dict(sweep,gds=pv['gds'],extracted=function['input'])
    elif geometry[:2]==(7,'fold'):
        from m02_7t_fold_inverter import access_directory
        from m02_7t_fold_inverter_measure import check_latch_function
        root=access_directory(drivers.parent,point,'LATCH_N')
        require(publication==root/'electrical'/point/'functional.json','Unexpected folded latch source')
        sample=load(handoff['inputs']['extraction'])
        require(handoff['inputs']['extraction']==ref(publication.with_name('extracted-latch.json'))
                and sample['route']==ref(root/'route.json'),'Wrong functional or routed source')
        routed=load(sample['route'])
        physical=load(routed['source'])
        plan=load(physical['plan'])
        ev=load(sample['extraction'])
        require(sample['point']==point and sample['variables']==variables and sample['design']==design
                and sample['master']==plan['master']=='research_7t_latch_n_v1'
                and physical['gds']==sample['gds'] and ev['gdsSha256']==sample['gds']['sha256']
                and ev['status']=='PASS' and ev['extractedNetlistSha256']==sample['netlist']['sha256'],
                'Sampled latch differs from routed extraction')
        check_latch_function(publication.parent,sample)
        function=dict(sample,input=sample['netlist'],passed=True)
        handoff=function
        sweep=dict(sweep,gds=physical['gds'],extracted=function['input'])
    elif geometry in ((9,'fold',2,0),(9,'fold',2,1)):
        dual=drivers.parent/'m02-dual-sequential-v1'
        master='research_hierarchical_latch'
        require(publication==dual/'function'/point/master/'receipt.json','Wrong dual-access functional source')
        function=handoff
        extraction=dual/'electrical'/attempt(geometry[3])/master/'receipt.json'
        require(function['extractionReceipt']==ref(extraction),'Wrong functional extraction')
        physical=load(function['extractionReceipt'])
        routed=load(load(physical['route'])['source'])
        require(routed['phase']==geometry[3] and routed['count']==2 and routed['gds']==physical['gds'],'Wrong routed latch phase')
        evidence=load(physical['extraction'])
        require(physical['master']==function['master']==master and function['input']==physical['netlist']
                and evidence['status']=='PASS' and evidence['extractedNetlistSha256']==physical['netlist']['sha256']
                and evidence['gdsSha256']==physical['gds']['sha256'],'Wrong dual-access extraction')
        checked(physical['netlist'])
        checked(physical['gds'])
        sweep=dict(sweep,gds=physical['gds'],extracted=physical['netlist'])
    else:
        require(geometry==(9,'fold',1,1), 'Different routed geometry')
        functions = [load(binding) for binding in handoff['functions']]
        function, = [item for item in functions if item['master']=='research_hierarchical_latch']
        inspection = load(handoff['inspection'])
        require(inspection['point']['pointId']==point and inspection['point']['variables']==variables,
                'Different library preflight')
        require(function['input']==domain['extractedNetlist']==sweep['extracted'] and sweep['master']==function['master'],
                'Routed extraction differs from the tested function')
    require(function['design']==design and function['point']==handoff['point']==point
            and function['variables']==handoff['variables']==variables and function['passed'] is True,
            'Functional measurement belongs to another point')
    manifest = load(function['modelManifest'])
    entry = checked(function['model'])
    require(str(variables['vth0Scale'])==str(manifest['scale']) and manifest['binCount']==180
            and function['model'] in function['models']
            and {str(checked(f).relative_to(entry.parent)):f['sha256'] for f in function['models']}
                =={f['path']:f['sha256'] for f in manifest['files']}, 'Wrong model closure or threshold')
    return function, domain, sweep


def measured_wave(path, independent, plan, arc):
    names = ('time','d','gate_n','q') if independent else ('time','v(sd_d)','v(sd_g)','v(sd_q)')
    with path.open() as stream:
        header = stream.readline().lower().split()
        columns = [header.index(name) for name in names]
        start = plan['expectedBeforeWindowSeconds'][0]
        end = plan['expectedAfterWindowSeconds'][1]
        rows = []
        previous = None
        for line in stream:
            values = line.split()
            row = [float(values[i]) for i in columns]
            timestamp = row[0]
            require(all(map(math.isfinite,row)) and (previous is None or previous < timestamp),
                    'Invalid or unordered timing waveform')
            # Keep one bracketing sample on either side for boundary interpolation.
            if timestamp < start:
                rows = [row]
            elif previous is None or previous < end:
                rows.append(row)
            previous = timestamp
        require(rows, 'Empty timing waveform')
    return timing.metrics(rows,plan,arc)


def timing_pins(independent):
    if independent:
        return 'XU1',dict(Q='Q',D='D',GATE_N='GATE_N',VDD='VDD',VSS='VSSREF')
    return 'Xcell',dict(Q='sd_q',D='sd_d',GATE_N='sd_g',VDD='sd_vdd',VSS='sd_vss')


def expected_deck(archived, folder_name, function, domain, wrapper, independent):
    original = checked(archived)
    require(original.parent.name==folder_name,'Wrong template arc or time step')
    text = original.read_text()
    old = checked(domain['modelWrapper'])
    require(text.count('"'+str(old)+'"')==1,'Model wrapper missing or ambiguous')
    prefix,pins = timing_pins(independent)
    text = bind_extraction(text,domain['extractedNetlist'],function,prefix,pins,load(domain['sweep'])['master'])
    return text.replace('"'+str(old)+'"','"'+str(wrapper)+'"')


def read_waveform_progress(point, publication, out):
    """Replay only committed captures without invoking a simulator or taking its writer lock."""
    function, domain, sweep = selected(point,publication)
    prepared = out/'prepared.json'
    result = dict(point=point,expectedCaptures=len(timing.ARCS)*4,captures={},pending=[])
    if not prepared.is_file():
        return dict(result,status='awaiting-preparation')
    binding = ref(prepared)
    saved = load(binding)
    header = dict(point=point,publication=ref(publication),source=ref(SOURCE),
                  model=function['modelManifest'],extracted=function['input'])
    require(all(saved[k]==v for k,v in header.items()),'Timing plan belongs to another sample')
    decks=[]
    wrapper=out/'model.sp'
    require(wrapper.read_text()==f'.lib "{checked(function["model"])}" tt\n','Timing model differs')
    archived_runs=iter(domain['runs'])
    for arc in timing.ARCS:
        for level in ('coarse','fine'):
            archived=next(archived_runs)
            folder=out/(arc+'-'+level)
            plan=timing.KIT/(folder.name+'-plan.json')
            plan_ref=ref(plan)
            require(plan_ref['sha256']==sweep['inputs'][str(plan)],'Timing policy changed')
            for independent in (False,True):
                deck=folder/('libcharx.cir' if independent else 'direct.cir')
                require(deck.read_text()==expected_deck(archived[deck.name],folder.name,function,domain,wrapper,independent),
                        'Timing stimulus differs from its selected test: '+str(deck))
                decks.append(ref(deck))
                key=folder.name+'/'+deck.stem
                receipt=deck.with_suffix('.measurement.json')
                if not receipt.is_file():
                    result['pending'].append(key)
                    continue
                record=read(receipt)
                wave=folder/('independent.dat' if independent else 'waveform.dat')
                require(record['inputs']==binding and record['plan']==plan_ref and
                        record['deck']==decks[-1] and record['wave']==ref(wave),'Timing capture source differs: '+key)
                values=measured_wave(wave,independent,load(plan_ref),arc)
                require(values==record['values'],'Timing capture differs from waveform: '+key)
                result['captures'][key]=values
    require(saved['decks']==decks and binding==ref(prepared),'Timing deck inventory changed')
    if not result['pending'] and (out/'comparison.json').is_file():
        summary=read(out/'comparison.json')
        for key,values in result['captures'].items():
            label,method=key.split('/')
            arc,level=label.rsplit('-',1)
            path='independent' if method=='libcharx' else 'direct'
            require(all(summary[arc+'/'+name][level][path]==v for name,v in values.items()),
                    'Timing comparison differs from waveform: '+key)
    result['status']='captures-complete' if not result['pending'] else 'partial'
    return result


def measure(point, publication, out, prepare_only):
    function, domain, sweep = selected(point,publication)
    source_inputs = sweep['inputs']
    timing.assembly.check_refs(source_inputs)
    entry = checked(function['model'])
    wrapper = out/'model.sp'
    materialize(wrapper,f'.lib "{entry}" tt\n')
    simulator, = [Path(p) for p in source_inputs if p.endswith('/ngspice')]
    startup, = [Path(p) for p in source_inputs if p.endswith('/spinit')]
    materialize(out/'spinit',startup.read_text())
    os.environ.update(HOME=str(out),SPICE_SCRIPTS=str(out),OMP_NUM_THREADS='1',
                      LIBCHARX_USE_CPP_WRDATA_PARSER='off',NGSPICE_MEAS_PRECISION='17')
    sys.path.insert(0,str(timing.CHECKS/'runtime'))
    from libcharx.spice import SpiceSimulator

    binding = dict(point=point, publication=ref(publication), source=ref(SOURCE),
                   model=function['modelManifest'], extracted=function['input'])
    jobs = []
    for index,(arc,level) in enumerate((a,l) for a in timing.ARCS for l in ('coarse','fine')):
        archived = domain['runs'][index]
        folder = out/(arc+'-'+level)
        folder.mkdir(exist_ok=True)
        planfile = timing.KIT/(folder.name+'-plan.json')
        require(source_inputs[str(planfile)]==ref(planfile)['sha256'], 'Timing plan changed')
        for independent in (False,True):
            key = 'libcharx.cir' if independent else 'direct.cir'
            deck = folder/key
            text = expected_deck(archived[key],folder.name,function,domain,wrapper,independent)
            materialize(deck,text)
            prefix,pins = timing_pins(independent)
            check_deck(ref(deck),function['input'],ref(wrapper),function['model'],function['master'],prefix,pins)
            jobs.append((arc,level,independent,deck,ref(planfile)))
    inputs = dict(binding,decks=[ref(job[3]) for job in jobs])
    prepared = out/'prepared.json'
    if prepared.exists():
        require(read(prepared)==inputs,'Different archived timing inputs')
    save(prepared,inputs)
    if prepare_only:
        return
    simulation_timeout = 600 if function.get('variables', {}).get('tx_arrangement') == 'interdigit' else 120
    metrics, runs, ordered = {}, [], []
    for arc,level,independent,deck,planref in jobs:
        folder = deck.parent
        plan = load(planref)
        wave = folder/('independent.dat' if independent else 'waveform.dat')
        receipt = deck.with_suffix('.measurement.json')
        log = folder/'ngspice.log'
        if not receipt.exists():
            if independent:
                engine = SpiceSimulator(simulator_path=str(simulator),working_dir=str(folder),timeout=simulation_timeout,retries=0)
                step = plan['maximumTimeStepSeconds']
                result = engine.run_simulation(deck.read_text(),raw_file=str(wave),tran_tstep_s=step,
                                               tran_tstop_s=plan['totalTransientSeconds'],tran_tmax_s=step)
                require(result.success,'Independent simulation failed: '+str(result.error_message))
            else:
                with log.open('w') as stream:
                    subprocess.run([simulator,'-b',deck],cwd=folder,stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=simulation_timeout)
        values = measured_wave(wave, independent, plan, arc)
        sample = dict(deck=ref(deck),wave=ref(wave))
        ordered.append(sample)
        evidence = dict(sample,plan=planref,inputs=ref(prepared),values=values)
        if not independent:
            report = log.read_text()
            require(re.search(r'(?m)^\s*num_threads\s+1\s*$',report),'Unexpected simulator thread count')
            for k,m in [('delaySeconds','sd_delay'),('transitionSeconds','sd_transition')]:
                native, = re.findall(r'(?m)^'+m+r'\s*=\s*([0-9.eE+-]+)',report)
                require(difference(float(native),values[k])<.001,'Native measurement differs')
            evidence['log'] = ref(log)
            runs.append({'ngspice.log':ref(log)})
        runs[-1].update({deck.name:ref(deck),wave.name:ref(wave)})
        if receipt.exists():
            require(read(receipt)==evidence,'Stored measurement differs from its waveform')
        else:
            save(receipt,evidence)
        for name,value in values.items():
            pair = metrics.setdefault(arc+'/'+name,{}).setdefault(level,{})
            pair['independent' if independent else 'direct'] = value
            if independent:
                pair['relativeDifference'] = difference(pair['direct'],value)
                require(pair['relativeDifference']<=.05,'Timing paths disagree')
    for samples in metrics.values():
        for method in ('direct','independent'):
            require(difference(samples['coarse'][method],samples['fine'][method])<=.05,'Time steps disagree')
    timing.assembly.check_refs(source_inputs)
    require(ref(publication)==binding['publication'] and selected(point,publication)[0]==function,'Point inputs changed')
    save(out/'receipt.json',dict(binding,master=function['master'],gds=sweep['gds'],scale=str(function['variables']['vth0Scale']),
                                 runs=ordered,metrics=metrics))
    save(out/'comparison.json',metrics)
    target=out/'timing-domain.json'
    save(target,dict(timingDomainComplete=True,finalInputRevalidation='passed',comparison=ref(out/'comparison.json'),
                     runs=runs,gdsSha256=sweep['gds']['sha256'],sweep=ref(out/'receipt.json'),extractedNetlist=function['input'],
                     modelWrapper=ref(wrapper),eligibleForFlow=False))
    expected=timing.expected_metrics(read(timing.functional.TEMPLATE)['contract'],'timing_only')
    save(out/'timing-replay.json',timing.timing_records(ref(target),expected))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--prepare-only',action='store_true')
    args=parser.parse_args()
    out=args.output.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'timing.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        measure(args.point,args.publication.resolve(),out,args.prepare_only)
