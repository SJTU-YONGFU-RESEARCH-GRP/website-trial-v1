"""Repeat a selected recovery or removal state boundary and replay the sequential contract."""
import argparse
import fcntl
from pathlib import Path

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref
from m02_dff_pex_event import read_sources
from m02_dff_release_aperture import deck, libchar_deck
from m02_dff_state_boundaries import trial_state
from m02_dff_state_endpoint_probe import capture_endpoint
from m02_selected_release_state_windows import archive_screen, screen
from sequential_bridge_contract import _bracket, digest, expected_metrics


def verify(qualification, role, kind, output, verify_only):
    return verify_kinds(qualification,role,[kind],output,verify_only)[kind]


def verify_kinds(qualification, role, kinds, output, verify_only):
    audit = screen(qualification)
    if not verify_only:
        archive_screen(qualification.parent/'selected-release-screen.json',audit)
    results = {}
    used = set()
    for kind in kinds:
        require(ref(qualification)==audit['qualification'],'Web selection changed during release verification')
        results[kind] = _verify_arc(audit,role,kind,output,verify_only,used)
    return results


def _verify_arc(audit, role, kind, output, verify_only, used):
    cell, = [row for row in audit['cells'].values() if load(row['request'])['asyncControl']['kind']==role]
    req = load(cell['request'])
    control = {'reset':'R','set':'S'}[role]
    arc = kind+'_'+control
    contract = read_sources({'reset':16,'set':0}[role])[0]['contract']
    metric, = [m for m in expected_metrics(contract).values() if m['identity']==arc]
    pins = dict(Q=req['pins']['Q'],C=req['pins']['CLK'],D=req['pins']['D'])
    pins[control] = req['pins']['async']
    path_records = {}
    previous_runs = len(used)
    policy = metric['bracketPolicy']
    for engine, path in cell['paths'].items():
        bounds = path['arcs'][kind]
        require(bounds['withinResolution'],'No measured state boundary')
        source = path['scan']
        scan = load(source)
        base = load(scan['request'])
        root = output/req['master']/arc/engine
        bracket = dict(resolutionSeconds=policy['resolutionSeconds'],passDirection=policy['passDirection'],converged=True)
        for label,key in [('fail','stateFailPs'),('pass','statePassPs')]:
            offset = bounds[key]
            body = (deck if engine=='direct' else libchar_deck)(base,-offset if kind=='recovery' else offset,scan['loadFf'])
            bracket[label+'CoordinateSeconds'] = offset/1e12
            trials = []
            for repeat in range(1,policy['repeats']+1):
                raw = capture_endpoint(base,scan['request'],source,arc,offset,root,engine,repeat,verify_only,body,metric,pins)
                windows = {}
                require(trial_state(raw,metric,pins,traces=windows)==label,'Repeated endpoint differs')
                native = load(raw['nativeProcess'])
                trials.append(dict(method='transient_measurement',origin='measured',measurementContextSha256=digest(metric),
                    runId=native['runId'],simulatorExitCode=native['simulatorExitCode'],timedOut=native['timedOut'],
                    nativeProcess=raw['nativeProcess'],deck=raw['deck'],waveform=raw['waveform'],rawMeasurement=raw['log'],
                    coordinateSeconds=offset/1e12,passed=label=='pass',failureReason=None if label=='pass' else 'output_state_window',
                    beforeWindows=windows['before'],afterWindows=windows['after'],phaseWindows={}))
            bracket[label+'Trials'] = trials
        record = dict(value=bracket['passCoordinateSeconds'],method='transient_measurement',origin='measured',
                      measurementContextSha256=digest(metric),bracket=bracket)
        _bracket(record,metric,used)
        path_records['independent' if engine=='libcharx' else 'direct'] = record
    require(len(used)-previous_runs==4*policy['repeats'],'Repeated run identity')
    folder = output/req['master']/arc
    selected = audit['qualification']
    legacy = folder/(cell['request']['sha256']+'.json')
    if legacy.is_file() and read(legacy)['qualification']==selected:
        target = legacy
    else:
        target = folder/(digest(dict(qualification=selected,request=cell['request']))+'.json')
    evidence = dict(qualification=selected,request=cell['request'],metric=metric,paths=path_records)
    with target.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if target.exists() or verify_only:
            require(read(target)==evidence,'Published bracket differs from repeated measurements')
        else:
            from m02_selected_dff_state_campaign import publish
            publish(target,evidence)
    return target


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('qualification',type=Path)
    p.add_argument('role',choices=['reset','set'])
    p.add_argument('kind',choices=['recovery','removal'])
    p.add_argument('output',type=Path)
    p.add_argument('--verify-only',action='store_true')
    args = p.parse_args()
    print(verify(args.qualification.resolve(),args.role,args.kind,args.output.resolve(),args.verify_only),flush=True)
