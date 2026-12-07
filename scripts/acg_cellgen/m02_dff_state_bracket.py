"""Repeat both endpoints on two stimulus paths and verify one selected DFF data constraint."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from m02_dff_state_boundaries import trial_state
from m02_dff_state_endpoint_probe import probe
from m02_dff_pex_event import read_sources
from research_admission import read_json
from sequential_bridge_contract import _bracket, bracket_within_resolution, digest, expected_metrics


def verify(request, arc, low, high, output, workers, verify_only=False):
    ctrl = request['asyncControl']['kind']
    contract = read_sources({'set':0,'reset':16}[ctrl])[0]['contract']
    metric = next(m for m in expected_metrics(contract).values() if m['identity']==arc.replace('-','_D_'))
    policy = metric['bracketPolicy']
    scale = 10**12
    if (not bracket_within_resolution(low/scale,high/scale,policy['resolutionSeconds']) or high<=low
            or policy['passDirection']!='increasing' or policy['constraintAcceptanceCriterion']!={'kind':'state_only'}):
        raise ValueError('Endpoints do not form a candidate state-only bracket')
    pins=dict(Q=request['pins']['Q'],C=request['pins']['CLK'],D=request['pins']['D'])
    pins['S' if ctrl=='set' else 'R']=request['pins']['async']
    def measure(job):
        side, offset, repeat = job
        raw = probe(request,arc,offset,output,stimulus=side,repeat=repeat,verify_only=verify_only)
        process = read_json(raw['nativeProcess'])
        windows = {}
        state = trial_state(raw,metric,pins,traces=windows)
        if state!=('pass' if offset==high else 'fail'):
            raise ValueError(f'{side} trial {repeat} at {offset} ps was {state}')
        trial = dict(method='transient_measurement',origin='measured',measurementContextSha256=digest(metric),
                     nativeProcess=raw['nativeProcess'],deck=raw['deck'],waveform=raw['waveform'],rawMeasurement=raw['log'],
                     coordinateSeconds=offset/scale,passed=state=='pass',beforeWindows=windows['before'],
                     afterWindows=windows['after'],phaseWindows={},failureReason=None if state=='pass' else 'output_state_window')
        trial.update({k:process[k] for k in ('simulatorExitCode','timedOut','runId')})
        return trial
    paths = {}
    used = set()
    for side in ('libcharx','independent'):
        jobs=[(side,k,r) for k in (low,high) for r in range(1,1+policy['repeats'])]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            trials=list(pool.map(measure,jobs))
        bracket=dict(failCoordinateSeconds=low/scale,passCoordinateSeconds=high/scale,
                     resolutionSeconds=policy['resolutionSeconds'],passDirection=policy['passDirection'],converged=True)
        for label,k in [('pass',high),('fail',low)]:
            bracket[label+'Trials']=[trial for job,trial in zip(jobs,trials) if job[1]==k]
        record=dict(value=high/scale,measurementContextSha256=digest(metric),origin='measured',
                    method='transient_measurement',bracket=bracket)
        runs=set()
        _bracket(record,metric,runs)
        if not runs.isdisjoint(used):
            raise ValueError('Stimulus paths reused a run')
        used.update(runs)
        paths[side]=record
    return dict(request=request['extractedDataEvidence']['baseRequest'],source=request['extractedDataEvidence']['arcs'][arc],
                arc=arc,metric=metric,paths=paths,distinctRuns=len(used))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('request',type=Path)
    parser.add_argument('arc',choices=['setup-rise','setup-fall','hold-rise','hold-fall'])
    parser.add_argument('low',type=int)
    parser.add_argument('high',type=int)
    parser.add_argument('output',type=Path)
    parser.add_argument('--workers',type=int,choices=range(1,5),default=1)
    parser.add_argument('--verify-only',action='store_true',help='Require all native trials to exist')
    args=parser.parse_args()
    output=args.output.resolve()
    result=verify(json.loads(args.request.read_text()),args.arc,args.low,args.high,output,args.workers,args.verify_only)
    target=output/'brackets'/result['source']['sha256']/f'{args.low}_{args.high}.json'
    target.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile('w',dir=target.parent,delete=False) as stream:
        json.dump(result,stream)
    Path(stream.name).replace(target)
    print(target)
