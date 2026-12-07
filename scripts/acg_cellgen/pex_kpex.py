"""Bounded KLayout 0.30.5 / KPEX 0.6.5 distributed RC extraction.

Run with the isolated KPEX Python interpreter. No system installation is changed.
KPEX's analytical 2.5D RC checker is required; independent DRC/LVS remains separate.
"""
import argparse
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time


def frozen(path):
    p = Path(path).resolve()
    return {'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}


def check_ref(ref):
    if frozen(ref['path']) != ref:
        raise ValueError('frozen asset differs: ' + str(ref.get('path')))
    return Path(ref['path'])


def spice_number(value):
    match = re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([a-z]*)', value.lower())
    if not match:
        raise ValueError('unsupported SPICE numeric value: ' + value)
    factors = {'':1, 'a':1e-18, 'f':1e-15, 'p':1e-12, 'n':1e-9,
               'u':1e-6, 'm':1e-3, 'k':1e3, 'meg':1e6, 'g':1e9, 't':1e12}
    number = float(match[1]) * factors[match[2]]
    if not math.isfinite(number) or number <= 0:
        raise ValueError('nonpositive/nonfinite RC value')
    return number


def inspect_netlist(text, cell, ports):
    """Validate actual output, preserving every extracted element and its units."""
    lines=[]
    for line in text.splitlines():
        line=line.strip()
        if not line or line.startswith('*'): continue
        if line.startswith('+'):
            if not lines: raise ValueError('orphan continuation')
            lines[-1] += ' ' + line[1:]
        else: lines.append(line)
    counts={'devices':0, 'resistors':0, 'capacitors':0}
    names=set(); seen_subckt=False; ended=False; cap_sum=0.; resistance_sum=0.
    for line in lines:
        fields=line.split(); name=fields[0]; kind=name[0].upper()
        if name.upper()=='.SUBCKT':
            if seen_subckt or ended or fields[1]!=cell or len(fields[2:])!=len(ports) or set(fields[2:])!=set(ports):
                raise ValueError('extracted subcircuit/port coverage differs')
            seen_subckt=True; continue
        if name.upper()=='.ENDS':
            if not seen_subckt or ended: raise ValueError('invalid subcircuit end')
            ended=True; continue
        if not seen_subckt or ended or name in names:
            raise ValueError('invalid/duplicate extracted element')
        names.add(name)
        if kind in ('R','C'):
            if len(fields)!=4 or fields[1]==fields[2]: raise ValueError('invalid RC element')
            value=spice_number(fields[3])
            if kind=='R':counts['resistors']+=1;resistance_sum+=value
            else:counts['capacitors']+=1;cap_sum+=value
        elif kind=='X':
            if len(fields)<8 or fields[5] not in ('sky130_fd_pr__nfet_01v8','sky130_fd_pr__pfet_01v8_hvt'):
                raise ValueError('unsupported extracted device/model')
            params=dict(item.lower().split('=',1) for item in fields[6:])
            spice_number(params['l']);spice_number(params['w'])
            counts['devices']+=1
        else: raise ValueError('unexpected extracted statement: '+name)
    if not ended or not all(counts.values()): raise ValueError('missing device/distributed R/C extraction')
    return {**counts, 'summedCapacitanceFarads':cap_sum, 'summedResistanceOhms':resistance_sum,
            'geometryUnit':'micrometre', 'rcValuesAreSIWithSpiceSuffixes':True}


def inventory(root, output):
    files=[frozen(p) for p in sorted(root.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc']
    output.write_text(json.dumps({'root':str(root), 'files':files},indent=2,allow_nan=False)+'\n')
    return frozen(output)


def _run_native(command, log, environment, timeout):
    """Keep native children inside the dedicated outer worker cancellation fence."""
    if os.getpgrp() != os.getpid():
        raise RuntimeError('PEX requires a dedicated driver process group')
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        raise RuntimeError('PEX process cleanup requires Linux pidfd support')
    group = os.getpgrp()
    def members():
        found = []
        for entry in os.scandir('/proc'):
            if not entry.name.isdigit() or int(entry.name) == os.getpid():
                continue
            pid = int(entry.name)
            try:
                if os.getpgid(pid) == group:
                    found.append(pid)
            except ProcessLookupError:
                pass
        return found
    def send(pids, sig):
        for pid in pids:
            try:
                fd = os.pidfd_open(pid)
                try:
                    if os.getpgid(pid) == group:
                        signal.pidfd_send_signal(fd, sig)
                finally:
                    os.close(fd)
            except ProcessLookupError:
                pass
    # No new session/group: outer worker SIGKILL must reach native descendants.
    proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                            env=environment)
    try:
        return proc.wait(timeout=timeout)
    finally:
        previous = signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            send(members(), signal.SIGTERM)
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline and members():
                time.sleep(0.05)
            send(members(), signal.SIGKILL)
            proc.wait(timeout=0.5)
        finally:
            signal.signal(signal.SIGTERM, previous)


def measured_database(payload):
    reference = payload['measuredExtraction']
    receipt_path = check_ref(reference)
    receipt = json.loads(receipt_path.read_text())
    cell = payload['cell']
    substrate = payload['substrateNet']
    command = receipt['command']
    reduced = payload.get('preserveSmallCapacitances') is False
    worker = '--kpex-worker' if reduced else '--kpex-worker-full-rc'
    if reduced:
        if ('capacitanceReduction' in receipt or Path(command[1]) != check_ref(receipt['extractor'])
                or command[7:14] != ['--2.5D', '--mode', 'RC', '--blackbox', 'y', '--threads', '1']):
            raise ValueError('Measured database requires the original native reduction policy')
    elif receipt.get('capacitanceReduction') != {'mode': 'retain-all', 'minimumFf': 0.0}:
        raise ValueError('Measured database requires the retain-all reduction policy')
    if (receipt['status'] != 'PASS' or receipt['gdsSha256'] != payload['gds']['sha256']
            or receipt['substrateParameter'] != {'lvs_sub': substrate}
            or sorted(receipt['ports']) != sorted(payload['ports'])
            or receipt['trustedInventories'] != {k: payload[k] for k in receipt['trustedInventories']}
            or set(receipt['trustedInventories']) != {'expectedRuntimeInventory', 'expectedKpexInventory', 'expectedPythonKLayoutInventory'}
            or receipt['runtimeArchive'] != payload['runtimeArchive']
            or receipt['installationReport'] != payload['installationReport']
            or command[2:6] != [worker, substrate, 'extract', '--pdk']
            or command[6] != 'sky130A' or '--gds' not in command
            or command[command.index('--cell') + 1] != cell):
        raise ValueError('Measured LVS database does not match this extraction')
    native = receipt_path.parent / 'native' / ('cell__' + cell)
    expected = native / (cell + '.lvsdb.gz')
    reports = [item for item in receipt['nativeReports'] if item['path'] == str(expected)]
    if len(reports) != 1:
        raise ValueError('Measured LVS database missing from extraction receipt')
    return check_ref(reports[0])


def run(payload, output, timeout):
    import klayout.db as kdb
    import klayout_pex
    if kdb.__version__!='0.30.5' or importlib.metadata.version('klayout-pex')!='0.6.5':
        raise ValueError('requires exact KLayout Python 0.30.5 and KPEX 0.6.5')
    source=check_ref(payload['gds']);cell=payload['cell'];ports=payload['ports']
    substrate=payload.get('substrateNet')
    if not isinstance(substrate,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',substrate) or substrate not in ports:
        raise ValueError('explicit substrateNet must be an exact declared port')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',cell) or not isinstance(ports,list) or len(set(ports))!=len(ports):
        raise ValueError('invalid cell/ports')
    # Native RPM RPATH points to /usr/lib64/klayout. Inhibit it explicitly so the
    # pinned binary cannot accidentally load newer machine-global KLayout libs.
    archive=check_ref(payload['runtimeArchive']);install_report=check_ref(payload['installationReport'])
    runtime=Path(payload['runtimeRoot']).resolve();binary=runtime/'usr/bin/klayout';libs=runtime/'usr/lib64/klayout'
    loader=Path('/lib64/ld-linux-x86-64.so.2')
    base=[str(loader),'--inhibit-rpath','','--library-path',str(libs)]
    version=subprocess.check_output(base+[str(binary),'-v'],text=True,timeout=10).strip()
    if version!='KLayout 0.30.5':raise ValueError('requires exact KLayout CLI 0.30.5')
    loaded=subprocess.check_output(base+['--list',str(binary)],text=True,timeout=10)
    klayout_lines=[line for line in loaded.splitlines() if 'libklayout_' in line]
    if not klayout_lines or any(str(libs)+'/' not in line for line in klayout_lines):
        raise ValueError('KLayout loaded libraries outside pinned runtime')
    (output/'loaded-libraries.txt').write_text(loaded)
    wrapper=output/'klayout-pinned'
    import shlex
    wrapper.write_text('#!/bin/sh\nexec '+' '.join(shlex.quote(x) for x in base+[str(binary)])+' "$@"\n');wrapper.chmod(0o755)
    package=Path(klayout_pex.__file__).parent
    technology=inventory(package,output/'kpex-technology-inventory.json')
    runtime_ref=inventory(runtime,output/'klayout-runtime-inventory.json')
    python_api=inventory(Path(kdb.__file__).parent.parent,output/'python-klayout-inventory.json')
    trusted_inventories = {}
    for name, actual in [('expectedRuntimeInventory',runtime_ref),('expectedKpexInventory',technology),('expectedPythonKLayoutInventory',python_api)]:
        expected = payload[name]
        check_ref(expected)
        if actual['sha256'] != expected['sha256']:
            raise ValueError('runtime differs from trusted inventory: '+name)
        trusted_inventories[name] = expected
    output_spice=output/'extracted.rc.spice'
    retain_all = payload.get('preserveSmallCapacitances', False)
    if type(retain_all) is not bool:
        raise ValueError('preserveSmallCapacitances must be a boolean')
    worker = '--kpex-worker-full-rc' if retain_all else '--kpex-worker'
    order = payload.get('capacitanceMergeOrder')
    if order is not None:
        if order != 'physical-v1' or retain_all or 'measuredExtraction' not in payload:
            raise ValueError('Physical merge order requires reduced database replay')
        worker = '--kpex-worker-physical'
    command=[sys.executable,str(Path(__file__).resolve()),worker,substrate,'extract','--pdk','sky130A','--2.5D','--mode','RC','--blackbox','y','--threads','1',
             '--gds',str(source),'--cell',cell,'--out_dir',str(output/'native'),'--out_spice',str(output_spice),'--check','y']
    database = None
    if 'measuredExtraction' in payload:
        if not retain_all and 'preserveSmallCapacitances' not in payload:
            raise ValueError('Database replay requires an explicit capacitance policy')
        database = measured_database(payload)
        pos = command.index('--gds')
        command[pos:pos + 2] = ['--lvsdb', str(database)]
    started=time.monotonic()
    environment = {**os.environ, 'KPEX_KLAYOUT_EXE': str(wrapper)}
    if database is not None and not retain_all:
        environment['PYTHONHASHSEED'] = '0'
    with (output/'kpex.log').open('w') as log:
        returncode=_run_native(command,log,environment,timeout)
    if returncode!=0:raise ValueError('KPEX RC extraction/check failed; see kpex.log')
    summary=inspect_netlist(output_spice.read_text(),cell,ports)
    evidence={'schemaVersion':'acg.extracted-spice.v1','tool':'KLayout','status':'PASS',
              'extractionScope':'parasitic-rc','parasiticsIncluded':True,'spiceScale':'1u',
              'gdsSha256':payload['gds']['sha256'],'extractedNetlistSha256':frozen(output_spice)['sha256'],
              'extractor':frozen(__file__),'technology':technology,'runtimeInventory':runtime_ref,
              'rawExtractedNetlist':frozen(output_spice),'klayoutBinary':frozen(binary),
              'loadedLibraries':frozen(output/'loaded-libraries.txt'),'command':command,
              'runtimeArchive':frozen(archive),'installationReport':frozen(install_report),
              'pythonKLayoutInventory':python_api,'pythonExecutable':frozen(sys.executable),
              'trustedInventories':trusted_inventories,
              'versions':{'klayoutPython':kdb.__version__,'klayoutCLI':version,'kpex':'0.6.5'},
              'engine':'KPEX analytical 2.5D distributed RC','checkRCNetlist':True,
              'substrateParameter':{'lvs_sub':substrate},'ports':ports,'summary':summary,
              'elapsedSeconds':time.monotonic()-started,
              'limitations':['Analytical 2.5D technology model; not signoff extraction.',
                             'KPEX dummy schematic LVS mismatch is not LVS signoff; independent DRC/LVS evidence is required.']}
    reports=[frozen(p) for p in sorted((output/'native').rglob('*')) if p.is_file() and p.suffix in ('.gz','.log','.csv','.cir','.spice')]
    if retain_all:
        evidence['capacitanceReduction'] = {'mode': 'retain-all', 'minimumFf': 0.0}
    if order is not None:
        evidence['capacitanceMergeOrder'] = order
    if database is not None:
        evidence['measuredExtraction'] = payload['measuredExtraction']
        evidence['inputLvsDatabase'] = frozen(database)
        if not retain_all:
            evidence['workerPythonHashSeed'] = 0
    evidence['nativeReports']=reports
    (output/'extraction-evidence.json').write_text(json.dumps(evidence,indent=2,allow_nan=False)+'\n')
    return evidence


def use_physical_merge_order():
    """Give native KPEX a stable ordering of anonymous endpoints during reduction."""
    from klayout_pex.rcx25 import extraction_results as er
    from klayout_pex.rcx25.capacitance_distributor import CapacitanceDistributor

    from_networks = CapacitanceDistributor.from_networks.__func__
    merge = er.merged_small_capacitances
    labels = {}

    def capture(cls, networks):
        networks = list(networks)
        sites = {}
        for network, names in networks:
            for node in network.nodes:
                name = names[node.node_id]
                if not re.search(r"\.\$[0-9]+\.", name):
                    continue
                loc = node.location
                # Coordinates, layer and physical node kind survive instance renumbering.
                box, point = loc.box, loc.point
                key = (network.net_name, node.layer_name, node.node_kind, loc.kind,
                       box.lower_left.x, box.lower_left.y, box.upper_right.x, box.upper_right.y,
                       point.x, point.y)
                sites.setdefault(name, set()).add(key)
        ordered = sorted((tuple(sorted(keys)), name) for name, keys in sites.items())
        if len({key for key, _ in ordered}) != len(ordered):
            raise ValueError("Anonymous KPEX endpoints share a physical sort key")
        labels.clear()
        labels.update({name: f"@m02physical_{i:08d}" for i, (_, name) in enumerate(ordered)})
        return from_networks(cls, networks)

    def reduce(values, parents, threshold):
        if threshold != 1e-3:
            raise ValueError("Unexpected KPEX reduction threshold")
        nodes = {n for k in values for n in (k.net1, k.net2)}
        if any(re.search(r"\.\$[0-9]+\.", n) and n not in labels for n in nodes):
            raise ValueError("Missing physical sort key for extracted node")
        undo = {label: name for name, label in labels.items()}
        if nodes.intersection(undo) or set(parents.values()).intersection(undo):
            raise ValueError("Physical sort label collides with extracted net")
        def renamed(key, mapping):
            return er.NetCoupleKey(mapping.get(key.net1, key.net1),
                                   mapping.get(key.net2, key.net2)).normed()
        canonical = {renamed(k, labels): v for k, v in values.items()}
        merged = merge(canonical, {labels.get(n, n): p for n, p in parents.items()}, threshold)
        return {renamed(k, undo): v for k, v in merged.items()}

    CapacitanceDistributor.from_networks = classmethod(capture)
    er.merged_small_capacitances = reduce


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--input',required=True);parser.add_argument('--output',required=True);parser.add_argument('--timeout',type=float,default=120)
    args=parser.parse_args();output=Path(args.output).resolve();output.mkdir(parents=True,exist_ok=False)
    payload=json.loads(Path(args.input).read_text())
    if not math.isfinite(args.timeout) or not 0<args.timeout<=600:raise ValueError('timeout outside bounded range')
    run(payload,output,args.timeout)


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1] in ('--kpex-worker', '--kpex-worker-full-rc', '--kpex-worker-physical'):
        if sys.argv[1] == '--kpex-worker-physical':
            use_physical_merge_order()
        if sys.argv[1] == '--kpex-worker-full-rc':
            from klayout_pex.rcx25 import extraction_results
            if extraction_results.MIN_NODE_CAPACITANCE != 1e-3:
                raise ValueError('Unexpected native KPEX capacitance threshold')
            extraction_results.MIN_NODE_CAPACITANCE = 0.0
        substrate=sys.argv[2]
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',substrate):
            raise ValueError('invalid internal substrate argument')
        del sys.argv[1:3]
        from klayout_pex.klayout.lvs_runner import LVSRunner
        from klayout_pex.__main__ import main as worker_main
        LVSRunner.SCRIPT_PARAMETERS['lvs_sub']=substrate
        raise SystemExit(worker_main())
    def interrupted(signum, frame):
        raise KeyboardInterrupt('PEX interrupted')
    signal.signal(signal.SIGTERM,interrupted)
    main()
