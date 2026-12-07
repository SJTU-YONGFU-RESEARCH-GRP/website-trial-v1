"""Bind published state-only release measurements to a selected parent DFF."""
from m02_7t_dff_catalog import load
from dff_producer import require


def resolve(request, measurement=None):
    parent = dict(request)
    binding = parent.pop('releaseStateEvidence',None)
    if binding is None:
        require(measurement is None or 'releaseState' not in measurement,'Missing release-state evidence')
        return parent,None
    manifest = load(binding)
    require(load(manifest['request'])==parent and manifest['measurements'] and
            set(manifest['measurements'])<={'recovery','removal'},'Release-state source differs from selected parent')
    values = {}
    for kind,source in manifest['measurements'].items():
        proof = load(source)
        control = {'reset':'R','set':'S'}[parent['asyncControl']['kind']]
        require(proof['qualification']==manifest['qualification'] and proof['request']==manifest['request']
                and proof['metric']['identity']==kind+'_'+control,'Wrong release bracket identity')
        values[kind] = max(path['value'] for path in proof['paths'].values())
    record = dict(source=binding,passSeconds=values)
    if measurement is not None:
        require(measurement.get('releaseState')==record,'Published release-state limits differ')
    return parent,record
