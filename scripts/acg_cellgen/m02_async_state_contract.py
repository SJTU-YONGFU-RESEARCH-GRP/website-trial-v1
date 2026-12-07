"""Reconstruct both contract brackets from each independent pulse acquisition's raw waveform."""
import argparse
from pathlib import Path

from m02_7t_dff_catalog import read, ref, save
from m02_async_pulse_state_windows import inspect_trial
from m02_dff_pex_event import read_sources
from research_admission import checked, read_json
from sequential_bridge_contract import _bracket, digest, expected_metrics
from sequential_latch_capacitance_v1 import window


def verify(manifest, output=None):
    proof = read(manifest)
    report, = read_json(proof['pulseMeasurement'])['cells']
    request = read_json(proof['request'])
    if report['request']!=proof['request'] or report['qualification']!=proof['qualification']:
        raise ValueError('Contract trial selection differs from the exported cell')
    from m02_verify_async_pulse import verify_sweep
    source = request['extractedPulseEvidence']
    original = read_json(read_json(source)['request'])
    if (any(request.get(key)!=value for key,value in original.items()) or report['source']!=source
            or report['published']!=verify_sweep(original,source)):
        raise ValueError('State windows use a different published sweep or operating point')
    contract,_ = read_sources({'reset':16,'set':0}[request['asyncControl']['kind']])
    key = 'pulse_'+{'reset':'R','set':'S'}[request['asyncControl']['kind']]+'_active'
    meta, = [m for m in expected_metrics(contract['contract']).values() if m['identity']==key]
    bracket = report['stateBracket']
    if bracket['status']!='verified' or proof['boundsPs']!={k:bracket[k] for k in ('failPs','passPs')}:
        raise ValueError('Different exported bounds')
    phase, = meta['observationPhases']
    policy = meta['bracketPolicy']
    seen = set()
    records = {}
    for side in ('direct','independent'):
        bounds = dict(passDirection=policy['passDirection'],resolutionSeconds=policy['resolutionSeconds'],converged=True)
        for label in ('fail','pass'):
            width = bracket[label+'Ps']
            coord = width*1e-12
            bounds[label+'CoordinateSeconds'] = coord
            trials = []
            for repeat,sample in enumerate(bracket['repeats'][str(width)]):
                receipt = sample[side]['trial']
                record = read_json(receipt)
                deck = checked(record['deck'])
                expected = checked(proof['stateData']).parents[4]/'pulse-probes'/proof['request']['sha256']/str(width)
                if repeat:
                    expected = expected/('repeat-'+str(repeat))
                run = deck.parent.resolve()
                if (run.parent != (expected/side).resolve() or run in seen or
                        any(checked(record[k]).resolve()!=run/name for k,name in
                            [('deck','test.cir'),('log','ngspice.log'),('waveform','waveform.dat')])):
                    raise ValueError('Reused or misplaced pulse acquisition')
                seen.add(run)
                observed = inspect_trial(request,meta,width,record,report['published']['loadFf'],side)
                if observed != {k:v for k,v in sample[side].items() if k!='trial'} or observed['status']!=label:
                    raise ValueError('Contract endpoint differs from the measured state')
                rows = [list(map(float,line.split())) for line in checked(record['waveform']).read_text().splitlines()]
                traces = {}
                for name,state in [('before',meta['before']),('after',meta['after']),(phase['id'],phase['state'])]:
                    interval = observed['windows'][name]
                    lo,hi = interval['startSeconds'],interval['endSeconds']
                    gap = meta['windowPolicy']['maximumSampleGapSeconds']
                    samples = window(rows,lo,hi,gap)
                    traces[name] = {pin:dict(expectedLevel=state[pin],startSeconds=lo,endSeconds=hi,maxSampleGapSeconds=gap,
                        samples=[[row[0],row[i]] for row in samples]) for i,pin in enumerate(('Q','C',meta['arc']['related'],'D'),1)}
                trials.append(dict(runId=str(run),method='transient_measurement',origin='measured',
                    simulatorExitCode=0,timedOut=False,measurementContextSha256=digest(meta),coordinateSeconds=coord,
                    passed=label=='pass',failureReason=None if label=='pass' else 'output_state_window',
                    deck=record['deck'],waveform=record['waveform'],rawMeasurement=receipt,
                    sweepPulse=dict(startSeconds=6e-9,endSeconds=6e-9+coord),beforeWindows=traces['before'],
                    afterWindows=traces['after'],phaseWindows={phase['id']:traces[phase['id']]}))
            bounds[label+'Trials'] = trials
        entry = dict(value=bounds['passCoordinateSeconds'],bracket=bounds)
        _bracket(entry,meta,set())
        records[side] = entry
    result = dict(source=ref(manifest),metric=key,measurementContextSha256=digest(meta),paths=records)
    if output is not None:
        save(output,result)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    verify(args.manifest.resolve(),args.output.resolve())
