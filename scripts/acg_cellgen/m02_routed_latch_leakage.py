"""Measure a routed latch on its qualified functional model, with restartable state trials."""
import argparse
import fcntl
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

from dff_producer import netlist_ports
from m02_7t_dff_catalog import load, read, ref, save, verify
from m02_7t_latch_assembly_v1 import check_refs
import m02_7t_latch_leakage as default_protocol
from m02_7t_latch_leakage_crosscheck import STATES
from sequential_latch_capacitance_v1 import require
from sequential_latch_promotion_v1 import leakage_value

def trial(out, name, state, method, step, circuit):
    key=f'{name}-{method}-{step}'
    deck=out/(key+'.cir')
    if deck.exists():
        require(deck.read_text()==circuit,'trial inputs changed')
    else:
        deck.write_text(circuit)
    case=dict(state=state,path=method,stepSeconds=step*1e-12,deck=str(deck),sha256=ref(deck)['sha256'])
    request=save(out/(key+'.json'),case)
    receipt=out/(key+'-verified.json')
    if receipt.exists():
        saved=read(receipt)
        require(saved['request']==request,'saved trial request differs')
        verify(saved)
        return saved
    number=1
    while (out/f'{key}-attempt-{number}').exists():
        number+=1
    work=out/f'{key}-attempt-{number}'
    subprocess.run([sys.executable,str(out/'acquire.py'),request['path'],str(work)],check=True,timeout=300)
    result=read(work/'case.json')
    require(result['case']==case and result['status']=='PASS' and result['metrics']['quietCheck'],'quiet check failed')
    files=[ref(work/f) for f in ('case.json','native.log','trace.txt','original.cir','actual.cir','startup/spinit')]
    saved=dict(request=request,case=files[0],files=files,deck=ref(deck))
    save(receipt,saved)
    return saved

def measure(source, out, nine_track):
    protocol=default_protocol
    expected_lock='54d27d02f755d6ec555dcebd8c6338bbf7c98fdabc86ce0d74505a6b39d553ed'
    if nine_track:
        policy=Path(__file__).resolve().parents[2]/'evidence/acg-m02-9t-latch-coordinate-v1/settling-801ns-v1'
        derivation=read(policy/'derivation.json')
        check_refs(derivation['drivers'])
        expected_lock='24cb3c4dffcb2c5fffe0d97d5a9c2f45802d69c3666cf667222a8481ba8e76b6'
        require(derivation['runtimeLock']==expected_lock,'9T runtime lock differs')
        spec=importlib.util.spec_from_file_location('nine_track_leakage',policy/'m02_7t_latch_leakage.py')
        protocol=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(protocol)
    checks=protocol.CHECKS
    source=source.resolve()
    extracted=read(source)
    functional=read(source.parent/'directed-function/receipt.json')
    verify(extracted)
    verify(functional)
    master=extracted['master']
    pex=Path(extracted['netlist']['path'])
    require(functional['passed'] and functional['master']==master and functional['input']==extracted['netlist'],'invalid function evidence')
    ports=netlist_ports(str(pex),master)
    require(len(ports)==5 and set(ports)=={'Q','GATE_N','D','VDD','VSS'},'unexpected latch terminals')
    lock=checks/'lock.json'
    check_refs({lock:expected_lock})
    inventory=read(lock)['files']
    check_refs(inventory)
    inputs=dict(extraction=ref(source),function=ref(source.parent/'directed-function/receipt.json'),lock=ref(lock),
                driver=ref(Path(__file__).resolve()),protocol=ref(Path(protocol.__file__).resolve()))
    manifest=out/'inputs.json'
    if manifest.exists():
        require(read(manifest)==inputs,'existing acquisition inputs differ')
    else:
        save(manifest,inputs)
    for name in ('acquire.py','checks.py','timestamp_bounds_ulp_v2.py'):
        shutil.copyfile(checks/name,out/name)
        check_refs({out/name:inventory[str(checks/name)]})
    runtime=out/'runtime'
    if not runtime.exists():
        runtime.symlink_to(checks/'runtime',target_is_directory=True)
    require(runtime.resolve()==(checks/'runtime').resolve(),'runtime snapshot differs')
    sys.path.insert(0,str(out))
    from checks import comparable
    wrapper=out/'model.sp'
    wrapper.write_text('.lib "'+functional['model']['path']+'" tt\n')
    pairs={}
    for name in STATES:
        state=dict(id=name,G=int(name[1]),D=int(name[3]),Q=int(name[5]))
        results={}
        for method,step in [('direct',80),('direct',40),('libcharx',40)]:
            circuit=protocol.bench(wrapper,pex,state,step,' '.join([*ports,master]))
            circuit=circuit.replace('.control','.save v(Q) v(GATE_N) v(D) v(VDD) v(VSS) i(VSUP) i(VRET)\n.control')
            results[method,step]=trial(out,name,state,method,step,circuit)
        fine=results['direct',40]['case']
        for r in results.values():
            windows=load(r['case'])['metrics']['windows']
            require(len(windows)==2 and all(comparable(w['supplyPowerW'],v['supplyPowerW']) for w,v in zip(windows,load(fine)['metrics']['windows'])),'quiet windows disagree')
        artifacts={str(Path(f['path']).relative_to(out)):f['sha256'] for r in results.values() for f in [*r['files'],r['request'],r['deck']]}
        report=save(out/(name+'-comparison.json'),dict(comparisons={name:'PASS'},artifacts=artifacts,model=ref(wrapper),inputs=inputs))
        pairs[name]=dict(direct=fine,independent=results['libcharx',40]['case'],report=report)
        leakage_value(pairs[name],name)
        save(out/'progress.json',pairs)
    verify(inputs)
    verify(functional)
    check_refs(inventory)
    save(out/'replay.json',dict(watts={n:leakage_value(p,n) for n,p in pairs.items()},gds=extracted['gds'],pex=extracted['netlist'],model=ref(wrapper),eligibleForFlow=False))
    save(out/'leakage.json',pairs)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('extraction',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--nine-track',action='store_true',help='Use the 801 ns 9T settling protocol')
    args=parser.parse_args()
    folder=args.out.resolve()
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        measure(args.extraction,folder,args.nine_track)
