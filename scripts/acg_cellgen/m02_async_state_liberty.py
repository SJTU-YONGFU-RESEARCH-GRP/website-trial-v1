"""Export selected, direct and independent DFF views with a replayed asynchronous state limit."""
import argparse
import fcntl
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, ref
from m02_async_pulse_state_windows import audit
from m02_dff_state_liberty import export
from m02_publish_dff_release import read_sta_pulse, sta_pulse_readback
from m02_read_dff_data_arcs import read_arcs
from m02_selected_dff_state_campaign import publish, selected_jobs
from research_admission import checked, read_json
from support_role_resolver import lib_groups


def update_pin(text, request, old_ps, pass_ps):
    cell = lib_groups(text,'cell')[request['master']]
    pin = lib_groups(cell,'pin')[request['pins']['async']]
    match, = re.finditer(r'(?m)^\s*min_pulse_width_low\s*:\s*([\d.eE+-]+)\s*;',pin)
    if (text.count(cell)!=1 or cell.count(pin)!=1 or abs(float(match.group(1))*1000-old_ps)>.0001
            or not re.search(r'time_unit\s*:\s*"1ns"\s*;',text)):
        raise ValueError('Unexpected parent asynchronous pulse value, Liberty cell or unit')
    revised = pin[:match.start(1)] + format(pass_ps/1000,'.12g') + pin[match.end(1):]
    return text.replace(cell,cell.replace(pin,revised))


def effective_pulse(request, measurement):
    if 'releaseStateEvidence' in request:
        from m02_release_state_binding import resolve
        request, _ = resolve(request, measurement)
    if 'clockStateEvidence' in request:
        from m02_clock_state_binding import parent_request
        request = parent_request(request,measurement)
    pulse = measurement['extractedPulse']
    binding = request.get('asyncStateEvidence')
    if pulse['evidence'] != request['extractedPulseEvidence']:
        raise ValueError('Different source pulse sweep')
    if binding is None and 'asyncState' not in measurement:
        return pulse
    proof = read_json(binding)
    parent = {key:value for key,value in request.items() if key not in ('asyncStateEvidence','stateDataEvidence')}
    if (read_json(proof['request'])!=parent or proof['stateData']!=request['stateDataEvidence']
            or proof['master']!=request['master'] or measurement['asyncState']!=dict(source=binding,boundsPs=proof['boundsPs'])):
        raise ValueError('Different asynchronous state measurement or selected request')
    return proof['boundsPs']


def build(release, measurement, output):
    folder = release/'web-selected-event-power-v1'
    row, = read(measurement)['cells']
    jobs = [j for j in selected_jobs(release,folder) if (j['coordinate'],j['role'])==(row['coordinate'],row['role'])]
    job = jobs[0]
    if (job['qualification'],job['request']) != (row['qualification'],row['request']):
        raise ValueError('Pulse observation differs from web selection')
    request = read_json(job['request'])
    if not row.get('probes'):
        raise ValueError('Pulse evidence needs dual-path probes')
    replay = audit(request,widths=sorted(map(int,row['probes'])),refine_bounds=True,verify_only=True,
                   output=folder/'pulse-probes'/job['request']['sha256'])
    if (any(row[k]!=v for k,v in json.loads(json.dumps(replay)).items())
            or replay['stateBracket']['status']!='verified'):
        raise ValueError('Pulse evidence differs from replayed state windows')
    bounds = {k:replay['stateBracket'][k] for k in ('failPs','passPs')}
    state = export(jobs,folder/'independent-state-endpoints')
    if state['status']!='exported':
        raise ValueError('Missing repeated data measurements')
    data = read_json(state['manifest'])
    output.parent.mkdir(parents=True,exist_ok=True)
    with output.with_suffix('.lock').open('a') as lock, TemporaryDirectory(dir=output.parent) as tmp:
        fcntl.flock(lock,fcntl.LOCK_EX)
        stage = Path(tmp)/'views'
        stage.mkdir()
        views = {}
        for side,view in data['views'].items():
            target = stage/side
            target.mkdir()
            lib = target/'candidate.lib'
            lib.write_text(update_pin(checked(view['liberty']).read_text(),request,replay['published']['passPs'],bounds['passPs']))
            arcs = read_arcs(request,lib,target)
            if arcs['picoseconds']!=view['picoseconds']:
                raise ValueError('Data constraints changed during pulse export')
            log = sta_pulse_readback(request,lib,bounds,target)
            views[side] = dict(source=view['liberty'],liberty=dict(ref(lib),path=str(output/side/lib.name)),
                               pulseLog=dict(log,path=str(output/side/'pulse-opensta.log')),dataPs=arcs['picoseconds'])
        result = dict(master=request['master'],qualification=job['qualification'],request=job['request'],
                      pulseMeasurement=ref(measurement),stateData=state['manifest'],boundsPs=bounds,views=views)
        if output.exists():
            previous = read(output/'manifest.json')
            for side,view in views.items():
                saved = previous['views'][side]
                checked(saved['liberty'])
                read_sta_pulse(checked(saved['pulseLog']),request,bounds)
                view['pulseLog'] = saved['pulseLog']
            if result!=previous:
                raise ValueError('Previous pulse export differs from rebuilt views')
        else:
            publish(stage/'manifest.json',result)
            stage.rename(output)
    return ref(output/'manifest.json')


def stage_product(binding, folder):
    from m02_dff_async_state_producer import produce
    from m02_verify_paired_width_product import verify_outputs
    proof = read_json(binding)
    request = dict(read_json(proof['request']),stateDataEvidence=proof['stateData'],asyncStateEvidence=binding)
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'publication.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        template = folder/'request.json'
        if not template.exists():
            publish(template,request)
        if read(template)!=request:
            raise ValueError('Product directory belongs to another measurement')
        if not (folder/'producer').exists():
            produce(template,folder/'producer')
        verify_outputs(template,folder/'producer',producer=produce)
        return ref(folder/'producer/manifest.json')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('release','measurement','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--stage-product',type=Path,help='Package the three views for the platform and verify their reconstruction')
    args = parser.parse_args()
    binding = build(args.release.resolve(),args.measurement.resolve(),args.output.resolve())
    from m02_async_state_contract import verify as verify_contract
    verify_contract(checked(binding),args.output.resolve()/'contract-brackets.json')
    product = stage_product(binding,args.stage_product.resolve()) if args.stage_product else None
    print(json.dumps(dict(views=binding,product=product)))
