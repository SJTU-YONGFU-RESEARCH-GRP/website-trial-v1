"""Revalidate archived latch acquisitions when their orchestration program has changed."""
import argparse
import fcntl
from pathlib import Path
import m02_sample_routed_latch_charge as original
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import save
from sequential_latch_capacitance_v1 import require


def report_directory(out):
    plan = out/'prepared.json'
    if plan.is_file():
        producer = ref(Path(original.__file__).resolve())
        previous, = [b for b in read(plan)['bindings'] if b['path']==producer['path']]
        if previous != producer:
            return out/('replay-'+ref(Path(__file__).resolve())['sha256'])
    return out


def energy_receipt(out):
    reports = report_directory(out/'latch-charge')
    return (out if reports==out/'latch-charge' else reports)/'latch-energy.json'


def run(point, publication, leakage, out, prepare_only):
    reports = report_directory(out)
    if reports==out:
        return original.run(point,publication,leakage,out,prepare_only)
    # Rebuild the canonical decks and compare models, simulators, stimuli and pin order.
    reports.mkdir(exist_ok=True)
    canonical = reports/'canonical'
    canonical.mkdir(exist_ok=True)
    original.run(point,publication,None,canonical,True)
    proposed = read(canonical/'prepared.json')
    prior = read(out/'prepared.json')
    require(prior.keys()==proposed.keys() and all(prior[k]==proposed[k] for k in ('point','variables')),
            'Stored charge inputs differ')
    wrapper = out/'model.sp'
    fresh_wrapper = canonical/'model.sp'
    require(wrapper.read_bytes()==fresh_wrapper.read_bytes(),'Stored charge model differs')
    driver = ref(Path(original.__file__).resolve())
    bound = []
    for b in prior['bindings']:
        if b['path']==driver['path']:
            bound.append(driver)
        elif b==ref(wrapper):
            bound.append(ref(fresh_wrapper))
        else:
            bound.append(b)
    require(bound==proposed['bindings'] and prior['events'].keys()==proposed['events'].keys(),
            'Stored charge inputs or events differ')
    for event, methods in prior['events'].items():
        require(methods.keys()==proposed['events'][event].keys(),'Changed acquisition paths')
        for method, job in methods.items():
            new = proposed['events'][event][method]
            require(job['spec']==new['spec'] and original.checked(job['deck']).read_text()==
                    original.checked(new['deck']).read_text().replace(str(fresh_wrapper),str(wrapper)),
                    'Stored charge deck or specification differs')
    planfile = reports/'prepared.json'
    bindings = [driver if b['path']==driver['path'] else b for b in prior['bindings']]
    bindings += [ref(Path(__file__).resolve()),ref(canonical/'prepared.json')]
    save(planfile,dict(prior,bindings=bindings))
    if prepare_only:
        return
    function, _, _ = original.selected(point,publication)
    charge = original.charge
    source = read(original.ARCHIVE)
    contract = source['contract']
    metrics = charge.expected_metrics(contract)
    simulator, = [original.checked(b) for b in bindings if Path(b['path']).name=='ngspice']
    planned = prior['events']
    handoff = read(leakage)
    evidence = original.load(handoff['inputs'])
    measured = original.checked(evidence['modelRequest'])
    proof = original.routed_proof(measured,read(measured),function['input'],handoff['proof']['timing'],original.load(handoff['leakage']))
    require(handoff['point']==point and evidence['publication']==ref(publication) and proof==handoff['proof']
            and proof['modelEntry']==function['model'],'Timing and leakage belong to another charge plan')
    pairs = {}
    for index,(event,methods) in enumerate(planned.items()):
        pairs[event]={}
        for method,job in methods.items():
            deck=original.checked(job['deck'])
            spec=dict(source['pairedEvents'][event][method],deck=job['deck'])
            stem=f'event-{index:02d}-{method}-'
            for folder in sorted(out.glob(stem+'*'), key=lambda f:int(f.name[len(stem):])):
                record=charge.reuse(folder,method,spec,deck,metrics[event],contract,original.checked(function['input']),
                                    simulator,wrapper,lambda *_:deck.read_text())
                if record:
                    pairs[event][method]=record
                    break
            require(method in pairs[event], 'Archived event lacks a complete measurement: '+stem)
    bindings += [ref(leakage),ref(planfile)]
    result=charge.assemble(contract,pairs,binding_references=bindings)
    save(reports/'request.json',dict(contract=contract,pairedEvents=pairs,bindingReferences=bindings))
    save(reports/'result.json',result)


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
