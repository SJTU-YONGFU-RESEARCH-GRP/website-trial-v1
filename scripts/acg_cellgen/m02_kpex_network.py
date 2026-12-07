"""Compare extracted RC networks independently of KPEX segment numbering."""
from collections import Counter, defaultdict
import re

def network(path):
    incident=defaultdict(list)
    edges=[]
    circuit=[]
    ports=None
    for line in path.read_text().splitlines():
        fields=line.split()
        if not fields or fields[0].startswith('*'):
            continue
        if fields[0]=='.SUBCKT':
            if ports is not None or len(set(fields[2:]))!=len(fields[2:]):
                raise ValueError('Invalid KPEX ports')
            ports=fields[2:]
            circuit.append((fields[0],fields[1],*sorted(ports)))
        elif re.fullmatch('[RC]ext_[0-9]+',fields[0]):
            _,a,b,value=fields
            kind=fields[0][0]
            for n in (a,b):
                incident[n].append((kind,value))
            edges.append((kind,value,a,b))
        else:
            circuit.append(tuple(fields))
    labels={}
    for node,values in incident.items():
        # KPEX numbers internal routing segments in traversal order.
        region=re.sub(r'\.\$[0-9]+\.', '.$.', node)
        labels[node]=(region,tuple(sorted(values)))
    if not ports or not edges:
        raise ValueError('Missing KPEX ports or parasitics')
    if len(set(labels.values()))!=len(labels):
        # Preserve each actual node when first-neighbour signatures collide.
        # Different numbering then requires a separate full-graph equivalence proof.
        labels={node:('literal',node) for node in incident}
    graph=Counter((kind,value,*sorted((labels[a],labels[b]))) for kind,value,a,b in edges)
    return circuit,graph,ports,len(labels)
