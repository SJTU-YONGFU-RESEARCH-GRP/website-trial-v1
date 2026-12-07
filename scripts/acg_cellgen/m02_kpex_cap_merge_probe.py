"""Replay one KPEX RC extraction and audit how its small-capacitance merge handles node renaming."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys


def audit(merge, caps, owners, threshold):
    # Reverse only anonymous segment indices within the same net and layer.
    groups = {}
    for name in owners:
        match = re.fullmatch(r'(.*)\.\$(\d+)\.(\w+)', name)
        if match:
            groups.setdefault((match[1], match[3]), []).append(name)
    swap = {}
    for names in groups.values():
        ordered = sorted(names)
        swap.update(zip(ordered, reversed(ordered)))
    def renamed(key):
        return type(key)(swap.get(key.net1, key.net1), swap.get(key.net2, key.net2)).normed()
    renamed_caps = {renamed(k): val for k, val in caps.items()}
    renamed_owners = {swap.get(n, n): val for n, val in owners.items()}
    native = merge(caps, owners, threshold)
    changed = {renamed(k): val for k, val in merge(renamed_caps, renamed_owners, threshold).items()}
    if set(native) != set(changed):
        raise ValueError('Renaming changed the surviving capacitor endpoints')
    diffs = [dict(nodes=[k.net1, k.net2], beforeMergeFf=caps[k], nativeFf=v, renamedFf=changed[k])
             for k, v in native.items() if abs(v-changed[k]) > 1e-12]
    unreduced = merge(caps, owners, 0.0)
    renamed_unreduced = {renamed(k): val for k, val in merge(renamed_caps, renamed_owners, 0.0).items()}
    if unreduced != caps or unreduced != renamed_unreduced:
        raise ValueError('Zero threshold did not preserve every original element')
    return native, dict(thresholdFf=threshold, beforeMerge=len(caps), afterMerge=len(native),
                        differingCapacitors=diffs, unmergedInvariant=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    evidence = json.loads(args.evidence.read_bytes())
    command = evidence['command']
    substrate = evidence['substrateParameter']['lvs_sub']
    if command[2:5] != ['--kpex-worker', substrate, 'extract']:
        raise ValueError('Expected a recorded KPEX RC extraction')
    wrapper = args.evidence.resolve().parent/'klayout-pinned'
    args.output = args.output.resolve()
    args.output.mkdir(exist_ok=False)
    argv = command[4:]
    gds = Path(argv[argv.index('--gds')+1])
    if hashlib.sha256(gds.read_bytes()).hexdigest() != evidence['gdsSha256']:
        raise ValueError('GDS differs from archived extraction')
    argv[argv.index('--out_dir')+1] = str(args.output/'native')
    argv[argv.index('--out_spice')+1] = str(args.output/'extracted.rc.spice')
    os.environ['KPEX_KLAYOUT_EXE'] = str(wrapper)
    from klayout_pex.rcx25 import extraction_results
    from klayout_pex.klayout.lvs_runner import LVSRunner
    from klayout_pex.__main__ import main as extract
    merge = extraction_results.merged_small_capacitances
    reports = []
    def observed(caps, owners, threshold):
        result, report = audit(merge, caps, owners, threshold)
        reports.append(report)
        return result
    extraction_results.merged_small_capacitances = observed
    LVSRunner.SCRIPT_PARAMETERS['lvs_sub'] = substrate
    sys.argv = [sys.argv[0], *argv]
    status = extract()
    if status or not reports:
        raise RuntimeError(('Incomplete native extraction', status, len(reports)))
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    result = dict(gdsSha256=digest(gds), extractionEvidenceSha256=digest(args.evidence),
                  probeSha256=digest(Path(__file__)), moduleSha256=digest(Path(extraction_results.__file__)),
                  netlistSha256=digest(args.output/'extracted.rc.spice'), observations=reports)
    (args.output/'merge-audit.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
