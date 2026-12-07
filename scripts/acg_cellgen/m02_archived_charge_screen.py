"""Locate frozen 5 ps integral failures in archived waveforms without launching a transient."""
import argparse
import json
import math
import re
import runpy
from collections import Counter
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_native_dff_event import runtime, WORKER
from sequential_bridge_contract import power_events

RAILS = ('vsup', 'vret', 'vin_d', 'vin_c', 'vin_ctrl')


def check_rails(run, control, worker, *, step_seconds=5e-12):
    deck = checked(run['deck']).read_text()
    log = checked(run['log']).read_text()
    wave = worker['read_trace'](checked(run['waveform']), control)
    rows = {}
    intervals = set()
    for rail in RAILS:
        commands = re.findall(rf'(?im)^meas tran check_{rail} integ i\({rail}\) from=(\S+) to=(\S+)$', deck)
        values = re.findall(rf'(?im)^\s*check_{rail}\s*=\s*([0-9e.+-]+)', log)
        require(len(commands) == len(values) == 1, 'Missing or ambiguous integral for '+rail)
        interval = tuple(map(float, commands[0]))
        intervals.add(interval)
        signal = 'VIN_'+control if rail == 'vin_ctrl' else rail.upper()
        samples = worker['_interval'](wave['time'], wave['i('+signal+')'], *interval, step_seconds + 1e-17)
        waveform = worker['_integral'](samples)
        native = float(values[0])
        require(math.isfinite(native) and math.isfinite(waveform), 'Nonfinite integral for '+rail)
        scale = max(abs(native), abs(waveform))
        ratio = abs(native-waveform)/scale if scale else 0.
        rows[rail] = dict(nativeC=native, waveformC=waveform, relativeDifference=ratio, passed=ratio<=.05)
    require(len(intervals)==1, 'Measurement windows disagree')
    return dict(intervalSeconds=next(iter(intervals)), rails=rows, deck=run['deck'], log=run['log'],
                waveform=run['waveform'])


def screen(source, output):
    baseline_ref = ref(source)
    if output.exists():
        prior = json.loads(output.read_text())
        require(prior.get('baseline') == baseline_ref and prior.get('scope') == 'archived coarse integral screen only',
                'Output belongs to another input or report type')
    baseline = load(baseline_ref)
    request = load(baseline['request'])
    control = request['asyncControl']['kind']
    domain = power_events('rising_'+control+'_dff', 0)
    require(baseline['measurements']==request['fullEventLoadEvidence'], 'Different measurement request')
    measured = load(baseline['measurements'])['cells'][request['master']]['events']
    keys = {item['id'] for item in domain}
    require(len(keys)==36 and keys==set(measured)==set(baseline['events']), 'Incomplete event domain')
    _, frozen = runtime(WORKER.parent/'shards-v2')
    worker = runpy.run_path(str(frozen))
    events = {}
    counts = Counter()
    for item in domain:
        key = item['id']
        row = baseline['events'][key]
        window = load(measured[key]['sources']['eventEnergy'])
        require(row['source']==window['source'], 'Different measured event source')
        pair = load(row['source'])
        run = pair['results']['independent']
        require(pair['event']==item and run['waveform']==row['paths']['independent']['waveform'],
                'Different archived waveform or event')
        result = check_rails(run, {'set':'S','reset':'R'}[control], worker)
        failures = [name for name, data in result['rails'].items() if not data['passed']]
        counts.update(failures)
        events[key] = dict(**result, failedRails=failures)
    checked(baseline_ref)
    output.parent.mkdir(parents=True, exist_ok=True)
    save(output, dict(baseline=baseline_ref, request=baseline['request'], worker=ref(frozen),
                      scope='archived coarse integral screen only', limit=.05, checkedEvents=len(events),
                      failedEvents=sum(bool(row['failedRails']) for row in events.values()),
                      failuresByRail=dict(counts), events=events))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    screen(args.baseline.resolve(), args.output.resolve())
