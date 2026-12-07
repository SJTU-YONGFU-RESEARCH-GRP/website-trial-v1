"""Align numbered KPEX nodes using resistors, then compare capacitor endpoints."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from m02_finish_replayed_pair import checked, read, ref


def network(path):
    edges = defaultdict(list)
    adjacency = defaultdict(list)
    for line in path.read_text().splitlines():
        if line.startswith(("Cext_", "Rext_")):
            _, left, right, value = line.split()
            kind = line[0]
            edges[kind].append((left, right, value))
            for node, other in ((left, right), (right, left)):
                adjacency[node]
                if kind == "R":
                    adjacency[node].append((other, value))
    if not edges["R"] or not edges["C"]:
        raise ValueError("Missing native RC network")
    return edges, adjacency


def diagnose(paths):
    nets = [network(p) for p in paths]
    colors = {(i, n): re.sub(r"\.\$\d+(?=\.)", ".$#", n)
              for i, (_, adj) in enumerate(nets) for n in adj}
    while True:
        keys = {(i, n): (colors[i, n], tuple(sorted((v, colors[i, m]) for m, v in links)))
                for i, (_, adj) in enumerate(nets) for n, links in adj.items()}
        palette = {k: j for j, k in enumerate(sorted(set(keys.values())))}
        refined = {node: palette[k] for node, k in keys.items()}
        if len(set(colors.values())) == len(palette):
            colors = refined
            break
        colors = refined
    counts = [Counter(colors[i, n] for n in adj) for i, (_, adj) in enumerate(nets)]
    result = dict(netlists=[ref(p) for p in paths], nodeCounts=[sum(c.values()) for c in counts],
                  uniqueResistorMapping=counts[0] == counts[1] and all(c == 1 for c in counts[0].values()))
    if not result["uniqueResistorMapping"]:
        result["ambiguousClasses"] = [sum(n > 1 for n in c.values()) for c in counts]
        return result
    names = {colors[0, n]: n for n in nets[0][1]}
    for kind in ("R", "C"):
        bags = [Counter((*sorted((names[colors[i, a]], names[colors[i, b]])), v)
                        for a, b, v in edges[kind]) for i, (edges, _) in enumerate(nets)]
        result[kind] = dict(counts=[sum(b.values()) for b in bags],
                            offlineOnly=list((bags[0]-bags[1]).elements()),
                            platformOnly=list((bags[1]-bags[0]).elements()))
    return result


def mismatch_summary(left, right):
    detail = diagnose([left, right])
    if not detail['uniqueResistorMapping']:
        return 'resistor node alignment is ambiguous or differs'
    return ', '.join(
        f"{kind} unmatched offline/platform {len(detail[kind]['offlineOnly'])}/{len(detail[kind]['platformOnly'])}"
        for kind in ('R', 'C'))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("comparison", type=Path)
    args = parser.parse_args()
    pair = read(args.comparison)
    offline = read(checked(read(checked(pair["offline"]))["extraction"]))
    platform = read(checked(pair["platform"]))
    print(json.dumps(diagnose([checked(d["rawExtractedNetlist"]) for d in (offline, platform)]), indent=2))
