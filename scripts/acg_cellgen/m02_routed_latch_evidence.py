"""Read routed-latch decks back against their sampled threshold and extracted port order."""
from pathlib import Path
import re

from dff_producer import netlist_ports
from m02_7t_dff_catalog import load, ref
from m02_7t_latch_leakage_crosscheck import STATES
from sequential_latch_capacitance_v1 import checked, require
from sequential_latch_promotion_v1 import leakage_value


def check_deck(binding, pex, wrapper, entry, master, prefix, port_names):
    require(checked(wrapper).decode() == f'.lib "{entry["path"]}" tt\n', 'unexpected model section or entry')
    text = checked(binding).decode()
    includes = re.findall(r'(?im)^\s*\.include\s+"([^"]+)"\s*$',text)
    require(sorted(includes) == sorted([wrapper['path'],pex['path']]), 'model or extraction differs')
    ports = netlist_ports(pex['path'], master)
    require(len(ports)==5 and set(ports)==port_names.keys(), 'unexpected extracted pins')
    instances = [line.split() for line in text.splitlines() if line.split()[:1]==[prefix]]
    require(instances == [[prefix,*[port_names[p] for p in ports],master]], 'instance pin order differs')


def routed_proof(measured, model, pex, timing, leakage, *, partial=False):
    variant = model['sourceProvenance']['thresholdVariant']
    manifest = load(variant['platformManifest'])
    require(variant['validatedBinCount']==manifest['binCount']==180 and variant['scale']==manifest['scale'],
            'sampled threshold mismatch')
    t = load(timing)
    sweep = load(t['sweep'])
    require(t['timingDomainComplete'] and t['finalInputRevalidation']=='passed' and len(t['runs'])==8
            and sweep['model']==variant['platformManifest'] and t['extractedNetlist']==sweep['extracted']==pex
            and t['gdsSha256']==sweep['gds']['sha256'], 'routed timing inputs differ')
    require(set(leakage)<=set(STATES) and (partial or set(leakage)==set(STATES)), 'missing or unknown leakage states')
    wrapper=t['modelWrapper']
    entrypath, = re.findall(r'^\.lib "([^"]+)" tt\n$',checked(wrapper).decode())
    entry=ref(Path(entrypath))
    root=Path(entrypath).parent
    files=[ref(root/f['path']) for f in manifest['files']]
    require(entry in files and [f['sha256'] for f in files]==[f['sha256'] for f in manifest['files']],
            'model entry or included file differs from platform manifest')
    require(t['modelWrapper']['path']==str(Path(timing['path']).parent/'model.sp'), 'timing model wrapper differs')
    master=sweep['master']
    physical={p:p for p in ['Q','GATE_N','D','VDD','VSS']}
    direct=dict(Q='sd_q',GATE_N='sd_g',D='sd_d',VDD='sd_vdd',VSS='sd_vss')
    independent=dict(physical,VSS='VSSREF')
    recorded = []
    for run in t['runs']:
        for deck,wave,prefix,names in [('direct.cir','waveform.dat','Xcell',direct),('libcharx.cir','independent.dat','XU1',independent)]:
            check_deck(run[deck],pex,wrapper,entry,master,prefix,names)
            checked(run[wave])
            recorded.append(dict(deck=run[deck],wave=run[wave]))
    require(recorded==sweep['runs'], 'sweep inventory differs')
    for state,pair in leakage.items():
        leakage_value(pair,state)
        report=load(pair['report'])
        folder=Path(pair['report']['path']).parent
        extraction=load(report['inputs']['extraction'])
        function=load(report['inputs']['function'])
        model_files = function.get('models')
        if model_files is None and 'functional' in function:
            folded = load(function['functional'])
            source = load(extraction['source'])
            require(folded['inputs']['extraction'] == extraction['source']
                    and extraction == dict(source, source=extraction['source'])
                    and source['modelManifest'] == variant['platformManifest']
                    and source['model'] == entry, 'folded leakage extraction/model differs')
            model_files = source.get('models')
            if model_files is None and source.get('variables',{}).get('tx_arrangement')=='interdigit':
                # This extractor stores the hashed manifest beside the entry point.
                model_files = [ref(Path(source['model']['path']).parent / item['path'])
                               for item in load(source['modelManifest'])['files']]
        require(extraction['master']==master and extraction['gds']==sweep['gds'] and extraction['netlist']==pex
                and function['passed'] and function['input']==pex and function['model']==entry
                and sorted(model_files or [],key=lambda r:r['path'])==sorted(files,key=lambda r:r['path']),
                'leakage inputs differ from propagation inputs')
        for method,step in [('direct',80),('direct',40),('libcharx',40)]:
            casefile=folder/f'{state}-{method}-{step}-verified.json'
            receipt=load(ref(casefile))
            case=load(receipt['case'])
            trial=load(receipt['request'])
            require(case['case']==trial and trial['state']['id']==state and trial['path']==method
                    and trial['stepSeconds']==step*1e-12 and case['status']=='PASS'
                    and case['metrics']['quietCheck'] and len(case['metrics']['windows'])==2,
                    'leakage trial differs')
            require(receipt['deck']==dict(path=trial['deck'],sha256=trial['sha256']) and
                    report['artifacts'][str(Path(trial['deck']).relative_to(folder))]==trial['sha256'], 'unregistered trial deck')
            if step==40:
                require(receipt['case']==pair['direct' if method=='direct' else 'independent'],'leakage case differs')
            check_deck(receipt['deck'],pex,report['model'],entry,master,'XU',physical)
    return dict(scale=variant['scale'],platformManifest=variant['platformManifest'],modelEntry=entry,
                modelRequest=ref(measured.resolve()),extractedNetlist=pex,timing=timing,timingDecks=16,
                leakageStates=len(leakage),leakageDecks=3*len(leakage))
