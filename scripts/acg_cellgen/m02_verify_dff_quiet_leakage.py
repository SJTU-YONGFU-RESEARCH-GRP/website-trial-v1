"""Replay static DFF measurements and compare overlapping states with the published source."""
import argparse
import hashlib
import json
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_dff_quiet_leakage import bench, observed, quiet_states, state_id
from m02_ibex_finish_from_floorplan import checked, save


def integrated_power(wave, supply):
    # Interpolate the current at both window edges before integrating nonuniform samples.
    begin, end = 80e-6, 90e-6
    energy = duration = 0.0
    with wave.open() as stream:
        next(stream)
        previous = None
        for line in stream:
            fields = line.split()
            t, p = float(fields[0]), -supply * float(fields[-1])
            if previous:
                t0, p0 = previous
                left, right = max(t0, begin), min(t, end)
                if right > left:
                    slope = (p - p0) / (t - t0)
                    energy += (right-left) * (p0 + slope*((left-t0)+(right-t0))/2)
                    duration += right-left
            previous = t, p
    if abs(duration - (end-begin)) > 1e-15:
        raise ValueError('Incomplete integration window')
    return energy/duration


def verify(index, publication):
    raw = index.read_bytes()
    data = json.loads(raw)
    req = read(publication/'request.json')
    release = read(publication/'published-check.json')
    identity = data['inputs']
    if (identity['publication'] != ref(publication/'published-check.json')
            or identity['request'] != ref(publication/'request.json')
            or identity['protocol'] != ref(Path(__file__).with_name('m02_dff_quiet_leakage.py').resolve())
            or load(release['characterization'])['request']['sha256'] != identity['request']['sha256']):
        raise ValueError('Capture belongs to a different request or protocol')
    checked(release['liberty'])
    baseline = load(req['leakageEvidence'])
    if (baseline['netlist'] != req['extractedNetlist'] or baseline['modelEntry'] != req['modelEntry']
            or baseline['models'] != req['models'] or baseline['conditions'] != req['conditions']):
        raise ValueError('Different baseline circuit or operating conditions')
    kind = req['asyncControl']['kind']
    control = 'R' if kind == 'reset' else 'S'
    legal = {state_id(s):s for s in quiet_states('rising_'+kind+'_dff', 0)}
    reference = {state_id({'C':s['clk'], 'D':s['d'], 'Q':s['q'], control:1}):s['leakageWatts']
                 for s in baseline['states']}
    missing = sorted(set(legal)-set(data['states']))
    if len(legal)!=12 or len(reference)!=4 or data['missing']!=missing:
        raise ValueError('Inconsistent measurement coverage')
    results = {}
    for name, row in data['states'].items():
        if legal.get(name)!=row['state'] or set(row['cases'])!={'direct','alternate'}:
            raise ValueError('Mislabeled quiet state')
        values = {}
        for label, recorded in row['cases'].items():
            folder = index.parent/name/label
            if (folder/'bench.sp').read_text()!=bench(req, row['state'], label=='alternate'):
                raise ValueError('Different quiet-state stimulus')
            if observed(req,row['state'],folder)!=recorded:
                raise ValueError('Invalid capture summary')
            watts = integrated_power(checked(recorded['wave']), req['conditions']['vddV'])
            if abs(watts-recorded['watts'])>0.001*recorded['watts']:
                raise ValueError('Integrated waveform disagrees with ngspice')
            if name in reference and abs(watts-reference[name])>0.05*reference[name]:
                raise ValueError('Published baseline disagrees at '+name)
            values[label] = watts
        if abs(values['direct']-values['alternate'])>0.05*max(values.values()):
            raise ValueError('Quiet-state preparations disagree')
        results[name] = dict(integratedWatts=values, priorWatts=reference.get(name))
    snapshot = index.parent/('leakage-'+hashlib.sha256(raw).hexdigest()+'.json')
    if not snapshot.exists():
        with snapshot.open('xb') as stream:
            stream.write(raw)
    if snapshot.read_bytes() != raw:
        raise ValueError('Different archived measurement snapshot')
    return dict(publication=identity['publication'], measurement=ref(snapshot), states=results,
                missing=missing, complete=not missing)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('measurement',type=Path)
    parser.add_argument('publication',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    save(args.output, verify(args.measurement.resolve(),args.publication.resolve()))
