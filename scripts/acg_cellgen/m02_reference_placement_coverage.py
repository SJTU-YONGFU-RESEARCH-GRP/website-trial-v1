"""Cross-check a placed reference ODB against the measured per-master PG inventory."""
import argparse
import json
from pathlib import Path

from openroad import Design, Tech
from m02_7t_dff_catalog import ref
from m02_ibex_finish_from_floorplan import checked, save


def connections(block):
    return {(inst.getName(), t.getMTerm().getName()): t.getNet().getName() if t.getNet() else None
            for inst in block.getInsts() for t in inst.getITerms()}


def audit(policy_path, measurements_path, reconnect_output=None):
    policy = json.loads(policy_path.read_text())
    measurements = json.loads(measurements_path.read_text())
    fixture = json.loads(checked(measurements['fixtureRequest']).read_text())
    if policy['selected'] != fixture['inputs']['catalog']:
        raise ValueError('Placement policy and fixture inventory differ')
    allowed = set(json.loads(checked(policy['selected']).read_text())['candidateMasters'])
    masters = measurements['masters']
    if allowed != set(masters):
        raise ValueError('Incomplete physical measurement inventory')
    unresolved = {}
    for name, entry in masters.items():
        if entry.get('error'):
            unresolved[name] = entry['error']
        elif entry.get('measurement', {}).get('pgGeometryVerified') is not True:
            raise ValueError('Missing physical verdict for ' + name)
    tech = Tech()
    design = Design(tech)
    design.readDb(str(checked(policy['placement'])))
    counts = {}
    orientations = {}
    affected = []
    for inst in design.getBlock().getInsts():
        name = inst.getMaster().getName()
        counts[name] = counts.get(name, 0) + 1
        orientation = inst.getOrient()
        orientations[orientation] = orientations.get(orientation, 0) + 1
        if name in unresolved:
            pins = {}
            for term in inst.getITerms():
                if term.getSigType() in ('POWER', 'GROUND'):
                    net = term.getNet()
                    pins[term.getMTerm().getName()] = net.getName() if net else None
            affected.append(dict(instance=inst.getName(), master=name, orientation=inst.getOrient(),
                                 locationDbu=list(inst.getLocation()), supplyNets=pins, reason=unresolved[name]))
    if counts != policy['observedCounts'] or not counts.keys() <= allowed:
        raise ValueError('Placed master inventory changed')
    from m02_placed_rail_contacts import measure
    original = measure(design.getBlock())
    repair = {}
    if reconnect_output is not None:
        if reconnect_output.exists():
            raise FileExistsError(reconnect_output)
        before = connections(design.getBlock())
        design.evalTclString('global_connect')
        after = connections(design.getBlock())
        if before.keys() != after.keys():
            raise ValueError('Terminal inventory changed')
        changed = {}
        targets = {'VPWR': 'VDD', 'VGND': 'VSS', 'VPB': 'VDD', 'VNB': 'VSS'}
        for key, previous in before.items():
            if previous != after[key]:
                pin = key[1]
                if previous is not None or pin not in targets or after[key] != targets[pin]:
                    raise ValueError('Unexpected connection change: ' + str(key))
                changed[pin] = changed.get(pin, 0) + 1
        design.writeDb(str(reconnect_output))
        restored_tech = Tech()
        restored = Design(restored_tech)
        restored.readDb(str(reconnect_output))
        if connections(restored.getBlock()) != after:
            raise ValueError('Serialized netlist differs')
        result = measure(restored.getBlock())
        if not result['passed'] or result['checkedPins'] != original['checkedPins']:
            raise ValueError('Reconnected checkpoint failed rail measurement')
        repair = dict(reconnected=dict(checkpoint=ref(reconnect_output), changedPins=changed,
                                       railContacts=result))
    return dict(**repair, placedRailContacts=original, policy=ref(policy_path), measurements=ref(measurements_path), placement=policy['placement'],
                dbuPerMicron=design.getBlock().getDbUnitsPerMicron(), instances=sum(counts.values()),
                affectedInstances=sorted(affected, key=lambda row: row['instance']),
                orientationCounts=orientations, usedMasters=len(counts), unresolvedMasters=sorted(unresolved),
                allUsedMastersPhysicallyVerified=not affected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('policy', 'measurements', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reconnect-output', type=Path)
    args = parser.parse_args()
    save(args.output, audit(args.policy.resolve(), args.measurements.resolve(), args.reconnect_output))
