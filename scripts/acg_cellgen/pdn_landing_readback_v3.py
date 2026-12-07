"""Fail-closed ledger readback; caller must bind all inputs and persist only on pass.

This checks ODB-record rectangle unions, not KLayout recursive shapes or labels.
A serialized GDS audit must filter physical shapes and check text separately.
"""
from pdn_landing_audit_v1 import audit
from pdn_landing_pg_graph_v1 import check

def verify(before, ledger, after, pg_nets, geometry_digest, technology_digest, bin_size, mark=lambda _: None):
    if ledger.get('geometryDigest') != geometry_digest or ledger.get('technologyDigest') != technology_digest:
        raise ValueError('source binding mismatch')
    if ledger.get('netsWithoutSelection') != []:
        raise ValueError('incomplete ledger')
    from collections import Counter
    import json
    def inventory(items): return Counter(json.dumps(x,sort_keys=True) for x in items)
    if inventory(before.get('obstacles',[])) != inventory(after.get('obstacles',[])) or inventory(before.get('seeds',[])) != inventory(after.get('seeds',[])):
        raise ValueError('instance pin or obstruction geometry changed')
    if before.get('instances') != after.get('instances') or inventory(before.get('placements',[])) != inventory(after.get('placements',[])):
        raise ValueError('instance count changed')
    for key in ('masterItems','btermItems'):
        if key in before and inventory(before[key]) != inventory(after.get(key,[])):
            raise ValueError('owned geometry changed: '+key)
    mark('union_start')
    result=audit(before['wires'],ledger,after['wires'])
    mark('union_end')
    if not result['exact']:
        raise ValueError('serialized wire geometry differs from source plus ledger')
    mark('graph_start')
    graph=check(after['wires']+after['seeds'],pg_nets,bin_size)
    mark('graph_end')
    if any(not r['allSeedsReachMet5'] for r in graph.values()):
        raise ValueError('supply seed does not reach met5: '+str({n:{'count':len(r['unconnectedSeedIndexes']),'firstIndexes':r['unconnectedSeedIndexes'][:10]} for n,r in graph.items() if not r['allSeedsReachMet5']}))
    return {'schema':'acg.pdn-landing-readback.v1','union':result,'pgGraph':graph,'qualification':'geometry_only'}
