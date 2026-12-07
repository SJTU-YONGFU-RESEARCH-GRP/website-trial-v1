"""Verify that both latch measurement paths used the selected model and extracted layout."""
import argparse
import json
import re
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref, verify
from sequential_latch_capacitance_v1 import checked, require


def verify_measurements(measured, pex, timing, leakage):
    model = read(measured)
    verify(model)
    variant = model['sourceProvenance']['thresholdVariant']
    require(load(variant['platformManifest'])['scale'] == variant['scale'], 'threshold manifest mismatch')
    routed = 'modelWrapper' in load(timing)
    if not routed or 'timingEvidence' in model:
        models = {v['path']: v['sha256'] for v in model['models']}
        require(load(model['timingEvidence'])['modelFiles'] == models, 'unverified model closure')
    if routed:
        # Routed decks bind their own model files through the sampled platform manifest.
        from m02_routed_latch_evidence import routed_proof
        return routed_proof(measured, model, pex, timing, leakage)
    inputs = {model['modelEntry']['path'], pex['path']}

    def deck(binding):
        data = checked(binding).decode()
        includes = re.findall(r'(?im)^\s*\.include\s+"([^"]+)"\s*$', data)
        require(len(includes) == 2 and set(includes) == inputs, 'latch deck uses a different model or extraction')

    t = load(timing)
    require(t['timingDomainComplete'] and t['finalInputRevalidation']=='passed' and len(t['runs'])==8,
            'incomplete propagation evidence')
    for run in t['runs']:
        deck(run['direct.cir'])
        deck(run['libcharx.cir'])
    states = {'G0D0Q0','G0D1Q1','G1D0Q0','G1D0Q1','G1D1Q0','G1D1Q1'}
    require(leakage.keys()==states, 'missing latch leakage state')
    for state,pair in leakage.items():
        source = load(load(pair['direct'])['source'])
        cases = source['states'][state]
        require(source['complete'] and cases['passed'] and len(cases['cases'])==2, 'incomplete leakage state')
        for case in cases['cases']:
            deck(case['deck'])
        independent = load(pair['independent'])
        case = independent['case']
        require(independent['status']=='PASS' and case['state']['id']==state, 'independent state differs')
        deck(dict(path=case['deck'],sha256=case['sha256']))
    return dict(scale=variant['scale'], platformManifest=variant['platformManifest'], modelEntry=model['modelEntry'],
                modelRequest=ref(measured.resolve()), extractedNetlist=pex, timing=timing, timingDecks=16,
                leakageStates=len(states), leakageDecks=18)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('measured','latch','result','out'):
        p.add_argument(name,type=Path)
    p.add_argument('--leakage',type=Path,help='Independent results from the selected six-state protocol')
    a=p.parse_args()
    from m02_sample_latch import measured_timing_result
    result=verify_measurements(a.measured,read(a.latch)['extractedNetlist'],ref(measured_timing_result(a.result).resolve()),
                               read(a.leakage or a.result/'leakage-independent/leakage.json'))
    a.out.write_text(json.dumps(result,indent=2)+'\n')
