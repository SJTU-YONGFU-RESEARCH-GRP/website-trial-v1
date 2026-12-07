"""Extract the routed 7T DFF after checking its full physical verification receipt."""
import argparse
import json
from pathlib import Path

import dff_official_physical as kit
import m02_7t_latch_assembly_v1 as audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('verified_cell', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    work = args.verified_cell.resolve()
    out = args.output.resolve()
    receipt = work / 'pv-receipt.json'
    pv = json.loads(receipt.read_text())
    records = {**pv['inputs'], **{str(work / p): h for p, h in pv['reports'].items()}}
    audit.check_refs(records)
    summary = json.loads(Path(pv['summary']['path']).read_text())
    gds = audit.ref(work / 'candidate.gds')
    ports = (work / 'reference.sp').read_text().splitlines()[0].split()
    if (pv['status'] != 'PASS' or summary['pass'] is not True
            or summary['gds_hash'] != 'sha256:' + gds['sha256']
            or summary['source_netlist_hash'] != 'sha256:' + audit.sha(work / 'reference.sp')
            or ports[:2] != ['.subckt', summary['topcell']]
            or ports[2:] not in (['D','CLK','RN','Q','VDD','VSS'], ['D','CLK','SN','Q','VDD','VSS'])):
        raise ValueError('Expected a verified named-port DFF layout')
    audit.check_refs({str(kit.PEX_DRIVER):kit.PEX_DRIVER_SHA, str(kit.PEX_TEMPLATE):kit.PEX_TEMPLATE_SHA})
    request = dict(json.loads(kit.PEX_TEMPLATE.read_text()), gds=gds, cell=ports[1], ports=ports[2:], substrateNet='VSS')
    out.mkdir(parents=True, exist_ok=False)
    audit.put(out / 'request.json', request)
    audit.run(out, 'extraction', [kit.PEX_INTERPRETER, str(kit.PEX_DRIVER), '--input', str(out / 'request.json'),
                                 '--output', str(out / 'pex'), '--timeout', '300'], 330, 16)
    evidence = out / 'pex/extraction-evidence.json'
    netlist = out / 'pex/extracted.rc.spice'
    if json.loads(evidence.read_text())['status'] != 'PASS' or not netlist.stat().st_size:
        raise ValueError('RC extraction did not pass')
    audit.check_refs(records)
    audit.put(out / 'receipt.json', dict(status='PASS', pv=audit.ref(receipt), driver=audit.ref(kit.PEX_DRIVER),
                                        request=audit.ref(out / 'request.json'), gds=gds, netlist=audit.ref(netlist),
                                        evidence=audit.ref(evidence)))


if __name__ == '__main__':
    main()
