"""Include physical, typed power-terminal conductors and cuts in PG graph."""
from pdn_landing_pg_graph_v1 import ORDER

def graph_shapes(after, pg_nets):
    if 'masterItems' not in after: raise ValueError('missing master pin inventory')
    added=[]; seen={}
    for x in after['masterItems']:
        net=x.get('net'); typ=x.get('signalType')
        if x.get('kind') != 'iterm' or net not in pg_nets: continue
        if typ not in ('POWER','GROUND') or x.get('terminalNet') != net: raise ValueError('inconsistent PG ownership')
        if net in seen and seen[net] != typ: raise ValueError('inconsistent PG type')
        seen[net]=typ
        if x.get('layer') not in ORDER: raise ValueError('unsupported typed PG layer')
        added.append({k:x[k] for k in ('layer','net','box','instance','terminal')})
    if set(seen) != set(pg_nets) or set(seen.values()) != {'POWER','GROUND'}: raise ValueError('incomplete typed PG inventory')
    return after['wires']+after['seeds']+added
