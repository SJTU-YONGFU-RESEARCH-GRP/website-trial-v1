"""Acquire or assemble paired input-charge events for a measured latch."""
import argparse
import json
import re
from pathlib import Path

import m02_7t_latch_assembly_v1 as a
import m02_7t_latch_measure_v1 as functional
from m02_7t_latch_timing_crosscheck import mapped
import m02_latch_measurement_context as context
from sequential_bridge_contract import expected_metrics
from sequential_latch_capacitance_v1 import assemble, checked, difference, integral, measured, require, trace, window
from dff_producer import crossings

TEMPLATES=functional.TEMPLATE.parents[1]/'latch-capacitance-assembly-v2/request.json'


TEMPLATE_SHA='082e979171c3b855d51902cf117ac0bfb3b57578a1855ec50bcc52815618d259'


def acquire(folder,path,old,meta,contract,sim,pex,model,timeout,render=mapped):
    folder.mkdir()
    checked(old['spec'])
    checked(old['deck'])
    spec=json.loads(Path(old['spec']['path']).read_text())
    deck=folder/'bench.cir'
    deck.write_text(render(Path(old['deck']['path']),pex,path=='independent',model))
    a.run(folder,'ngspice',[str(sim),'-b',str(deck)],timeout)
    logfile=folder/'ngspice.log'
    log=logfile.read_text()
    require(re.search(r'(?m)^\s*num_threads\s+1\s*$',log),'missing one-thread observation')
    record={k:old[k] for k in ('voltageColumn','currentColumn','spec')}
    record.update(deck=a.ref(deck),waveform=a.ref(folder/'waveform.dat'),process=a.ref(folder/'ngspice.status.json'))
    names,rows=trace(record['waveform'])
    role=meta['event']['input']
    start,end=spec['plan']['energyInterval']
    gap=spec['maximumStepSeconds']
    vi=names.index(record['voltageColumn'].lower())
    ci=names.index(record['currentColumn'].lower())
    samples=window(rows,start,end,gap)
    center,=crossings(samples,vi,.9,bool(meta['event']['after'][role]))
    plateau=[]
    for phase in ('before','after'):
        lo,hi=spec['baselineWindows'][phase][0]
        plateau.append(integral(window(rows,lo,hi,gap),ci)/(hi-lo))
    native_key=('sd_charge_vin_' if path=='direct' else 'charge_')+role.lower()
    value,=re.findall(r'(?m)^'+native_key+r'\s*=\s*([+0-9.eE-]+)',log)
    native=float(value)
    saved=integral(samples,ci)
    require(difference(native,saved)<=.05,'native/waveform integral mismatch')
    charge=-native+plateau[0]*(center-start)+plateau[1]*(end-center)
    item=dict(acquisitionPath=path,rawCharges={record['currentColumn'].lower():dict(nativeCoulombs=native,savedCoulombs=saved)},
              signedDiagnosticInputChargeCoulombs=charge,measuredInputT50Seconds=center,**record)
    from m02_ibex_finish_from_floorplan import save
    save(folder/'measurement.json',item)
    record['measurement']=a.ref(folder/'measurement.json')
    measured(record,meta,path,contract['pins'])
    return record


def reuse(folder, path, old, template, meta, contract, pex, sim, model, render=mapped):
    folder = folder.resolve()
    measurement = folder/'measurement.json'
    if not measurement.exists():
        return None
    previous = json.loads(measurement.read_text())
    record = {k:previous[k] for k in ('voltageColumn','currentColumn','spec','waveform','deck','process')}
    record['measurement'] = a.ref(measurement)
    require(all(record[k] == old[k] for k in ('spec','voltageColumn','currentColumn')), 'resume specification drift')
    checked(old['deck'])
    require(Path(record['deck']['path']).read_text() == render(template, pex, path=='independent',model), 'resume deck drift')
    require(json.loads(Path(record['process']['path']).read_text())['argv'] == [str(sim),'-b',str(folder/'bench.cir')], 'resume simulator drift')
    measured(record, meta, path, contract['pins'])
    return record


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--measured-model',type=Path)
    p.add_argument('--timeout-seconds',type=int,default=300,help='Wall time allowed per simulator invocation')
    p.add_argument('--reuse',type=Path,action='append',default=[],help='Previous cases to revalidate, repeat for multiple directories')
    p.add_argument('--events',type=int,nargs='+',help='Acquire only the listed zero-based event indices')
    p.add_argument('--assemble-only',action='store_true',help='Require existing measurements for every event and both paths')
    args=p.parse_args()
    if args.timeout_seconds<=0:
        p.error('--timeout-seconds must be positive')
    if args.assemble_only and (args.events or not args.reuse):
        p.error('--assemble-only requires --reuse and the full event set')
    work,out=args.work.resolve(),args.out.resolve()
    cfg,sim,pex,refs=context.common(work,out,args.measured_model)
    model=cfg['models']['entry']['path'] if args.measured_model else None
    refs[str(TEMPLATES)]=TEMPLATE_SHA
    a.check_refs(refs)
    source=json.loads(TEMPLATES.read_text())
    contract=source['contract']
    expected={k:m for k,m in expected_metrics(contract).items() if m['category']=='eventEnergy'}
    require(expected.keys()==source['pairedEvents'].keys(),'incomplete template event inventory')
    indices = set(args.events) if args.events else set(range(len(expected)))
    if not indices <= set(range(len(expected))):
        p.error('event index outside the template inventory')
    roots = [root.resolve() for root in args.reuse]
    pairs={}
    for i,(key,templates) in enumerate(source['pairedEvents'].items()):
        if i not in indices:
            continue
        pairs[key]={}
        for path, old in templates.items():
            name=f'event-{i:02d}-{path}'
            prior = None
            for root in roots:
                prior = reuse(root/name,path,old,Path(old['deck']['path']),expected[key],contract,pex,sim,model)
                if prior:
                    break
            if not prior and args.assemble_only:
                raise ValueError('Missing completed measurement: '+name)
            pairs[key][path]=prior or acquire(out/name,path,old,expected[key],contract,sim,pex,model,args.timeout_seconds)
        a.put(out/'progress.json',pairs)
    a.check_refs(refs)
    if len(pairs) != len(expected):
        return
    bindings=([cfg['bindings']['physicalPv'],cfg['extractionEvidence'],a.ref(pex)] if work==context.NINE else
              [a.ref(work/'pv-receipt.json'),a.ref(work/'pex/output/extraction-evidence.json'),a.ref(pex)])
    if args.measured_model:
        bindings.extend([a.ref(args.measured_model.resolve()),cfg['models']['entry']])
    a.put(out/'request.json',dict(contract=contract,pairedEvents=pairs,bindingReferences=bindings))
    a.put(out/'result.json',assemble(contract,pairs,binding_references=bindings))


if __name__=='__main__':
    main()
