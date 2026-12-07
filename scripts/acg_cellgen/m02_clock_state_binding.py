"""Resolve the parent request and measured clock limits for an M02 DFF publication."""
from m02_7t_dff_catalog import load


def parent_request(request, measurement=None):
    bindings = request.get('clockStateEvidence',{})
    published = measurement.get('clockState',{}) if measurement is not None else None
    if (('clockStateEvidence' in request and not bindings) or set(bindings)-{'high','low'}
            or published is not None and set(bindings)!=set(published)):
        raise ValueError('Clock-state evidence coverage differs')
    parent = {k:v for k,v in request.items() if k!='clockStateEvidence'}
    for level,binding in bindings.items():
        proof = load(binding)
        report = load(proof['measurement'])
        bounds = report['bracket']
        if (load(report['request'])!=parent or report['level']!=level or bounds['status']!='verified'
                or published is not None and published[level]!=dict(source=binding,boundsPs=[bounds['failPs'],bounds['passPs']])):
            raise ValueError('Clock publication differs from its parent or endpoint')
    return parent


def effective_widths(request, measurement):
    original = measurement['clockWidths']
    if original['source']!=request['clockWidthEvidence']:
        raise ValueError('Clock widths use a different original source')
    widths = dict(original['openstaPs'])
    states = measurement.get('clockState',{})
    if states:
        if 'stateData' not in measurement or 'asyncState' not in measurement:
            raise ValueError('Missing parent state measurements')
        bindings = {k:v['source'] for k,v in states.items()}
        parent_request(dict(request,stateDataEvidence=measurement['stateData']['source'],
                            asyncStateEvidence=measurement['asyncState']['source'],clockStateEvidence=bindings),measurement)
        for level,row in states.items():
            widths[level] = row['boundsPs'][1]
    return widths
