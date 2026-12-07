"""Run native global routing on a separately saved, pin-access-tested Ibex placement."""
import argparse
import os
import re
from pathlib import Path
import subprocess

from m02_finish_replayed_pair import (
    checked, copy_checkpoint, read, ref, routing_command, routing_log_lines, routing_progress,
    run_stage, save, supply_counts, verify_cts_constraints, verify_guides, verify_pin_layer,
    verify_routing_handoff, verify_full_capacity,
)


def verify_access_probe(inputs, proof):
    script = checked(inputs['probe'])
    commands = script.read_text().splitlines()
    for prefix, key in (('read_db -hier', 'aligned'), ('read_sdc', 'constraints'),
                        ('read_liberty', 'liberty')):
        expected = prefix+' {'+str(checked(inputs[key]))+'}'
        if [line for line in commands if line.startswith(prefix.split()[0]+' ')] != [expected]:
            raise ValueError('Pin access probe used a different '+key)
    log = checked(proof['log'])
    text = log.read_text()
    for pattern, expected in ((r'M02_ACCESS_MS (\d+)',proof['pinAccessMilliseconds']),
                              (r'#unique  instances\s*= (\d+)',proof['classes']),
                              (r'#stdCellPinNoAp\s*= (\d+)',0)):
        if re.findall('^'+pattern+'$',text,re.MULTILINE) != [str(expected)]:
            raise ValueError('Pin access result differs from native log: '+pattern)
    if (proof['classes'] <= 0 or proof['pinAccessMilliseconds'] <= 0
            or supply_counts(log,require_grid=True) != proof['supplies']
            or '[INFO DRT-0166] Complete pin access.' not in text.splitlines()):
        raise ValueError('Missing completed pin access and supply checks')


def route_hook(output, rails, full_capacity):
    if not full_capacity:
        return rails
    capacity = Path(__file__).with_name('m02_full_routing_capacity.tcl').resolve(strict=True)
    hook = output/'pre-global-route.tcl'
    hook.write_text(f'source {{{rails}}}\nsource {{{capacity}}}\n')
    return hook


def congestion_diagnosis(output):
    from m02_sampled_routing_recovery import congestion_snapshots, first_routing_resources
    receipt = read(output/'inputs.json')
    results = checked(receipt['database']).parent
    variant = results.relative_to(output/'work/results')
    reports,overlap = congestion_snapshots(output/'work/reports'/variant,track_locations=True)
    diagnosis=dict(reports=reports,overlap=overlap)
    resources=first_routing_resources((output/'run.log').read_text().splitlines())
    if resources is not None:
        diagnosis['routingResources']=resources
    return diagnosis


def run(probe, output, timeout, full_capacity=False):
    proof = read(probe/'probe-result.json')
    inputs_path = checked(proof['inputs'])
    if inputs_path != probe/'inputs.json' or checked(proof['log']) != probe/'access.log':
        raise ValueError('Pin access receipt belongs to another probe')
    inputs = read(inputs_path)
    verify_access_probe(inputs,proof)
    aligned = checked(inputs['aligned'])
    stage = checked(inputs['source'])
    constraints = checked(inputs['constraints'])
    rails = read(probe/'placed-rail-contacts.json')
    if (rails['database'] != inputs['aligned'] or not rails['measurement']['passed']
            or aligned != probe/'aligned.odb' or proof['pinAccessMilliseconds'] <= 0):
        raise ValueError('Missing aligned placement or supply evidence')
    original = stage.parent
    clocks = read(original/'clock-readback.json')
    cts = read(stage)
    if clocks['constraints'] != inputs['constraints'] or clocks['database'] != cts['output']:
        raise ValueError('Clock checkpoint differs from the probe')
    verify_cts_constraints(checked(read(original/'placed.json')['constraints']),constraints)
    base = cts['command']
    if base[-2:] != ['run','do-4_cts']:
        raise ValueError('Unexpected upstream clock-tree command')
    variant = constraints.parent.relative_to(original/'work/results')
    output.mkdir(exist_ok=False)
    work = output/'work'
    results = work/'results'/variant
    results.mkdir(parents=True)
    copy_checkpoint(aligned,results/'4_cts.odb')
    copy_checkpoint(constraints,results/'4_cts.sdc')
    base = [arg for arg in base[:-2] if not arg.startswith(('WORK_HOME=','NUM_CORES=','VIA_IN_PIN_MIN_LAYER='))]
    base.extend(['WORK_HOME='+str(work),'NUM_CORES=4','VIA_IN_PIN_MIN_LAYER=met2'])
    hook = route_hook(output,checked(inputs['railHook']),full_capacity)
    command = routing_command(base,['do-grt'],hook)
    receipt = dict(command=command,access=ref(probe/'probe-result.json'),database=ref(results/'4_cts.odb'),
                   constraints=ref(results/'4_cts.sdc'),timeoutSeconds=timeout,
                   fullCapacity=full_capacity,preGlobalRoute=ref(hook))
    save(output/'inputs.json',receipt)
    log = output/'run.log'
    env = dict(os.environ,PATH=str(original/'locked-bin')+os.pathsep+os.environ['PATH'])
    try:
        run_stage(command,env,log,timeout)
        native = work/'logs'/variant/'5_1_grt.log'
        verify_pin_layer(native,'grt','met2')
        if full_capacity:
            lines = native.read_text().splitlines()
            verify_full_capacity(lines)
        verify_routing_handoff(routing_log_lines(native,routing_progress(native),4),results,'grt',inputs['liberty'])
        supplies = supply_counts(log,require_grid=True)
        executable, = [arg.split('=',1)[1] for arg in base if arg.startswith('OPENROAD_EXE=')]
        database = results/'5_1_grt.odb'
        guides = verify_guides(database,results/'route.guide',executable)
        outcome = dict(status='global-route-verified',guides=guides,supplies=supplies,database=ref(database))
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        failure=dict(status='failed',error=str(exc),inputs=ref(output/'inputs.json'),log=ref(log))
        try:
            failure['congestion']=congestion_diagnosis(output)
        except (OSError,ValueError,KeyError) as diagnosis_error:
            failure['congestionReadError']=str(diagnosis_error)
        save(output/'result.json',failure)
        raise
    save(output/'result.json',dict(**outcome,inputs=ref(output/'inputs.json'),log=ref(log)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('probe',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--timeout-seconds',type=int,default=3600)
    parser.add_argument('--full-capacity',action='store_true',
                        help='Apply the M02 full-capacity policy to this research routing probe')
    parser.add_argument('--read-congestion',action='store_true',help='Read saved congestion reports without launching routing')
    args = parser.parse_args()
    if args.timeout_seconds <= 0:
        parser.error('Timeout must be positive')
    if args.read_congestion:
        import json
        output=args.output.resolve(strict=True)
        receipt=read(output/'result.json')
        if (checked(receipt['inputs'])!=output/'inputs.json'
                or checked(read(output/'inputs.json')['access'])!=args.probe.resolve()/'probe-result.json'
                or checked(receipt['log'])!=output/'run.log'):
            parser.error('Saved routing attempt belongs to another access probe')
        diagnosis=congestion_diagnosis(output)
        archived=receipt.get('congestion')
        if archived is not None and archived!={
                k:v for k,v in diagnosis.items() if k!='routingResources' or k in archived}:
            parser.error('Congestion reports differ from the archived failure')
        print(json.dumps(diagnosis,indent=2))
    else:
        run(args.probe.resolve(),args.output.resolve(),args.timeout_seconds,args.full_capacity)
