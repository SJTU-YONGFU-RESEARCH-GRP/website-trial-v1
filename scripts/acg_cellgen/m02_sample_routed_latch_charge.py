"""Measure a sampled routed latch's input charge using both archived acquisition protocols."""
import argparse
import fcntl
import os
from pathlib import Path

import m02_7t_latch_capacitance as charge
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_routed_latch_evidence import check_deck, routed_proof
from m02_sample_routed_latch_timing import bind_extraction, materialize, selected, SOURCE
from sequential_latch_capacitance_v1 import require

ARCHIVE = SOURCE.parents[1]/'capacitance-routed-v3/request.json'
PINS = {
    'direct': ('Xcell',dict(Q='sd_q',GATE_N='sd_g',D='sd_d',VDD='sd_vdd',VSS='sd_vss')),
    'independent': ('XU1',dict(Q='Q',GATE_N='GATE_N',D='D',VDD='VDD',VSS='VSSREF')),
}


def run(point, publication, leakage, out, prepare_only):
    function, _, sweep = selected(point,publication)
    template_extraction = SOURCE.parents[1]/'receipt.json'
    archived_netlist = read(template_extraction)['netlist']
    source_extraction = checked(function['extractionReceipt']) if function['variables']['pin_access_count']==2 else template_extraction
    extraction = read(source_extraction)
    require(extraction['netlist']==function['input'] and extraction['gds']==sweep['gds'], 'Wrong charge extraction')
    source = read(ARCHIVE)
    archive_inputs = {Path(b['path']).name:b for b in source['bindingReferences']}
    old_wrapper = archive_inputs['model.sp']
    template = load(archive_inputs['request.json'])
    require(source['contract']==template['contract'] and source['pairedEvents'].keys()==template['pairedEvents'].keys(),
            'Charge template inventory differs')
    model = checked(function['model'])
    wrapper = out/'model.sp'
    materialize(wrapper,f'.lib "{model}" tt\n')
    simulator = checked(archive_inputs['ngspice'])
    startup = checked(archive_inputs['spinit'])
    materialize(out/'spinit',startup.read_text())
    contract = template['contract']
    metrics = {k:v for k,v in charge.expected_metrics(contract).items() if v['category']=='eventEnergy'}
    require(metrics.keys()==source['pairedEvents'].keys(),'Incomplete charge event domain')
    bindings = [ref(publication),ref(ARCHIVE),ref(source_extraction),extraction['netlist'],
                extraction['extraction'],extraction['gds'],function['model'],function['modelManifest'],
                ref(wrapper),ref(simulator),ref(startup),ref(Path(charge.__file__)),ref(Path(__file__).resolve())]
    planned = {}
    for index,(key,pair) in enumerate(source['pairedEvents'].items()):
        require(pair.keys()==PINS.keys(), 'Expected both charge acquisition methods')
        planned[key] = {}
        for method,prior in pair.items():
            spec = template['pairedEvents'][key][method]
            require(all(prior[k]==spec[k] for k in ('spec','voltageColumn','currentColumn')), 'Wrong charge event specification')
            prefix,pins=PINS[method]
            check_deck(prior['deck'],archived_netlist,old_wrapper,archive_inputs['sky130-tt-teaching-cells.spice'],
                       function['master'],prefix,pins)
            deck = out/f'event-{index:02d}-{method}.cir'
            text = bind_extraction(checked(prior['deck']).read_text(),archived_netlist,function,prefix,pins)
            materialize(deck,text.replace('"'+old_wrapper['path']+'"',f'"{wrapper}"'))
            check_deck(ref(deck),function['input'],ref(wrapper),function['model'],function['master'],prefix,pins)
            planned[key][method]=dict(deck=ref(deck),spec=spec['spec'])
    plan = dict(point=point,variables=function['variables'],bindings=bindings,events=planned)
    planfile = out/'prepared.json'
    if planfile.exists():
        require(read(planfile)==plan,'Stored charge plan differs')
    else:
        save(planfile,plan)
    if prepare_only:
        return
    handoff = read(leakage)
    evidence = load(handoff['inputs'])
    measured = checked(evidence['modelRequest'])
    proof = routed_proof(measured,read(measured),function['input'],handoff['proof']['timing'],load(handoff['leakage']))
    require(handoff['point']==point and evidence['publication']==ref(publication) and proof==handoff['proof']
            and proof['modelEntry']==function['model'],'Timing and leakage belong to another charge plan')
    os.environ.update(HOME=str(out),SPICE_SCRIPTS=str(out),NGSPICE_MEAS_PRECISION='17')
    pairs = {}
    for index,(key,methods) in enumerate(planned.items()):
        pairs[key]={}
        for method,job in methods.items():
            deck = checked(job['deck'])
            def render(*args):
                return checked(job['deck']).read_text()
            old = dict(template['pairedEvents'][key][method],deck=job['deck'])
            stem = f'event-{index:02d}-{method}-'
            for attempt in range(1,1000):
                folder = out/(stem+str(attempt))
                if not folder.exists():
                    record = charge.acquire(folder,method,old,metrics[key],contract,simulator,checked(function['input']),
                                            wrapper,3600,render)
                    break
                record = charge.reuse(folder,method,old,deck,metrics[key],contract,checked(function['input']),
                                      simulator,wrapper,render)
                if record:
                    break
            else:
                raise ValueError('Exhausted charge trials: '+stem)
            pairs[key][method]=record
        save(out/'progress.json',pairs)
    bindings += [ref(leakage),ref(planfile)]
    for binding in bindings:
        checked(binding)
    result=charge.assemble(contract,pairs,binding_references=bindings)
    save(out/'request.json',dict(contract=contract,pairedEvents=pairs,bindingReferences=bindings))
    save(out/'result.json',result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('point')
    parser.add_argument('publication',type=Path)
    parser.add_argument('leakage',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--prepare-only',action='store_true')
    args=parser.parse_args()
    out=args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    with (out/'sample.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run(args.point,args.publication.resolve(),args.leakage.resolve(),out,args.prepare_only)
