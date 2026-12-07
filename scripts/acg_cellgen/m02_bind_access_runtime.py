"""Bind the measured 9T access inverter to the matching research inverter characterization runtime."""
import argparse
import json
from pathlib import Path
import subprocess

from m02_prepare_9t_access_catalog import read, reference, save, verified


def bind(access_receipt, library_refs, out):
    receipt = json.loads(access_receipt.read_bytes())
    source_ref = receipt['catalog']
    source = read(source_ref)
    entry, = source['entries']
    if source['schemaVersion'] != 'acg.experimental-single-height.v1' or entry['tracks'] != 9:
        raise ValueError('Expected the standalone 9T access catalog')
    cfg = read(entry['config'])
    library = json.loads(library_refs.read_bytes())['catalog']
    donor, = [c for c in read(library)['cells'] if c['id']=='ibex_inv_9t' and c['function']=='INV']
    donor_cfg = read(donor['config'])
    runtime = cfg['charRuntime']
    approved = donor_cfg['charRuntime']
    native = read(cfg['nativeProfile'])['generation']
    netlist = verified(native['netlist']).read_text().splitlines()
    pins = next(line.split()[2:] for line in netlist if line.lower().startswith('.subckt '+donor['subckt']+' '))
    template = read(approved['pexTemplate'])
    if template['cell']!=donor['subckt'] or set(template['ports'])!=set(pins):
        raise ValueError('Extraction template differs from native inverter ports')
    for name,value in runtime.items():
        if name in ('charInventory','pexTemplate'):
            continue
        other=approved[name]
        if isinstance(value,dict):
            verified(value)
            verified(other)
            if value['sha256']!=other['sha256']:
                raise ValueError('Characterization tool differs: '+name)
        elif value!=other:
            raise ValueError('Interpreter differs: '+name)
    inventory = approved['charInventory']
    proof=json.loads(subprocess.check_output([runtime['charInterpreter'],str(verified(runtime['runtimeVerifier'])),
        '--inventory',str(verified(inventory)),'--sha256',inventory['sha256']]))
    if proof['accepted'] is not True or proof['inventorySha256']!=inventory['sha256'] or proof['issues']:
        raise ValueError('Characterization runtime verification failed')
    out.mkdir(parents=True,exist_ok=True)
    runtime.update(charInventory=inventory,pexTemplate=approved['pexTemplate'])
    entry['config']=save(out/'diagnostic-config.json',cfg)
    catalog=save(out/'single-height-catalog.json',source)
    save(out/'binding.json',dict(source=source_ref,library=library,donor=donor['config'],catalog=catalog,
        inputReceipt=reference(access_receipt),runtimeVerification=proof,pexTemplate=approved['pexTemplate']))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('access_receipt','library_refs','out'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    bind(args.access_receipt,args.library_refs,args.out.resolve())
