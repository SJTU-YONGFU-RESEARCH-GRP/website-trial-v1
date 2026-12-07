"""Verify an expanded placement-derived buffer grid against its source and both published tables."""
import argparse
import json
import math
from pathlib import Path

from char_bridge import compare_metrics, reference_metrics
from m02_7t_dff_catalog import read,ref
from m02_ibex_finish_from_floorplan import checked,save


def checked_table_metrics(result, config, method, table):
    metrics = result['kpi_snapshot'][method]
    decoded = reference_metrics(checked(result['artifacts'][table]), config)
    if not metrics or metrics.keys() != decoded.keys() or any(
        not math.isclose(value, decoded[key], rel_tol=1e-8) for key, value in metrics.items()
    ):
        raise ValueError('Published table differs from measurement: ' + method)
    return metrics


def checked_comparison(directory):
    plan=read(directory/'grid-source.json')
    original=read(checked(plan['publication']))
    request=read(checked(plan['expanded']))
    config=request['scanLibcharConfig']
    filename=directory/'expanded-measurement/result.json'
    result=read(filename)
    if not result['accepted'] or result['code']!='PASS':
        raise ValueError('Expanded measurement failed: '+str(result.get('reason',result['code'])))
    previous=original['artifacts']
    artifacts=result['artifacts']
    for key in ('extractedNetlist','extractionEvidence','gds','bridgeScriptSha256','scanLibcharScriptSha256'):
        if previous[key]!=artifacts[key]:
            raise ValueError('Measurement input changed: '+key)
    old=json.loads(previous['characterizationConditionsCanonicalJson'])
    old.update(slewSeconds=config['slewSeconds'],loadFarads=config['loadFarads'])
    if old!=json.loads(artifacts['characterizationConditionsCanonicalJson']):
        raise ValueError('Expanded measurement changed more than the two axes')
    stats={}
    for method,table in [('directMetrics','directPathLiberty'),('libcharxMetrics','scanLibcharLiberty')]:
        metrics=checked_table_metrics(result,config,method,table)
        historical=original['kpi_snapshot'][method]
        # Input capacitance is characterized at the middle grid slew, which moves when the grid grows.
        anchors={k:v for k,v in historical.items() if json.loads(k)[2] not in ('rise_capacitance','fall_capacitance')}
        xx={k:metrics[k] for k in anchors}
        if not compare_metrics(anchors,xx)['accepted']:
            raise ValueError('Historical grid mismatch: '+method)
        corner={json.loads(k)[2]:v for k,v in metrics.items() if json.loads(k)[-2:]==[max(config['slewSeconds']),max(config['loadFarads'])]}
        stats[method]=dict(liberty=artifacts[table],metricCount=len(metrics),anchors=len(anchors),
                           exactAnchors=sum(xx[k]==v for k,v in anchors.items()),slowHeavyCorner=corner)
    a,b=[result['kpi_snapshot'][k] for k in ('directMetrics','libcharxMetrics')]
    if not compare_metrics(a,b)['accepted']:
        raise ValueError('Two paths disagree on expanded grid')
    delta=max((abs(v-b[k])/max(abs(v),abs(b[k])) if v or b[k] else 0) for k,v in a.items())
    return dict(plan=ref(directory/'grid-source.json'),measurement=ref(filename),
         slewSeconds=config['slewSeconds'],loadFarads=config['loadFarads'],paths=stats,maxRelativeDifference=delta)


def verify(directory):
    comparison = checked_comparison(directory)
    save(directory/'expanded-grid-comparison.json', comparison)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    verify(parser.parse_args().directory.resolve())
