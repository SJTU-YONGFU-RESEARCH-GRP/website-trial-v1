"""Read placement, terminal connectivity and saved detailed wires from OpenROAD."""
import hashlib
import json
import os
from pathlib import Path

import openroad


def inventory(path):
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(path))
    block = design.getBlock()
    placement = hashlib.sha256()
    connectivity = hashlib.sha256()

    def add(digest, fields):
        digest.update(json.dumps(fields, separators=(',', ':')).encode() + b'\n')

    instances = sorted(block.getInsts(), key=lambda obj: obj.getName())
    for inst in instances:
        name = inst.getName()
        add(placement, [name, inst.getMaster().getName(), str(inst.getOrient()), list(inst.getLocation())])
        for term in sorted(inst.getITerms(), key=lambda obj: obj.getMTerm().getName()):
            net = term.getNet()
            add(connectivity, ['instance', name, term.getMTerm().getName(), net.getName() if net else None])
    for port in sorted(block.getBTerms(), key=lambda obj: obj.getName()):
        net = port.getNet()
        add(connectivity, ['port', port.getName(), net.getName() if net else None])
    nets = list(block.getNets())
    for net in sorted(nets, key=lambda obj: obj.getName()):
        add(connectivity, ['net', net.getName(), str(net.getSigType())])
    return dict(top=block.getName(), instances=len(instances), nets=len(nets),
                placementSha256=placement.hexdigest(), connectivitySha256=connectivity.hexdigest(),
                wiredSignalNets=sum(net.getWire() is not None for net in nets
                                    if str(net.getSigType()) in ('SIGNAL','CLOCK')))


if __name__ == '__main__':
    result = inventory(Path(os.environ['M02_SNAPSHOT_DATABASE']))
    print('M02_SNAPSHOT_INVENTORY '+json.dumps(result), flush=True)
