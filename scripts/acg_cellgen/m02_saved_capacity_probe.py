"""Compare bounded global-routing runs under two capacity settings on the same saved access DB."""
import argparse
import fcntl
import os
import re
import subprocess
from pathlib import Path

from m02_finish_replayed_pair import (checked, copy_checkpoint, read, ref, resumed_routing_command,
                                      routing_log_lines, routing_progress, run_stage, save, saved_access_database)
from m02_paired_clock_rules import terminal_layer_congestion
from m02_sampled_routing_recovery import congestion_snapshots, first_routing_resources


def compare_arms(receipt, outcomes, iterations=1):
    historical = checked(read(receipt)['log'])
    clock_only = set(outcomes) == {'full', 'full-clock-met2'}
    baseline = outcomes['full' if clock_only else 'default']
    alternative = outcomes['full-clock-met2' if clock_only else 'full']
    with historical.open() as stream:
        historical_resources = first_routing_resources(line.rstrip('\n') for line in stream)
    if clock_only:
        if (baseline['resources'] != alternative['resources']
                or baseline['resources'].keys() != historical_resources.keys()
                or any(row['original'] != historical_resources[layer]['original']
                       for layer, row in baseline['resources'].items())):
            raise ValueError('Clock comparison changed the routing resource inventory')
    elif baseline['resources'] != historical_resources:
        raise ValueError('Default trial differs from the original resource inventory')
    plans = [read(checked(item['plan'])) for item in (baseline, alternative)]
    for plan in plans:
        if plan.get('iterations', 1) != iterations:
            raise ValueError('Capacity arms differ in iteration limit')
    for key in ('workDatabase', 'constraints', 'liberty', 'executable', 'rails', 'script'):
        if plans[0][key]['sha256'] != plans[1][key]['sha256']:
            raise ValueError('Capacity arms differ in ' + key)
    if baseline['savedAccessCount'] != alternative['savedAccessCount']:
        raise ValueError('Trials used different access inventories')
    net_counts = []
    for log in (historical, checked(baseline['nativeLog']), checked(alternative['nativeLog'])):
        connected = set()
        counts = set()
        with log.open() as stream:
            for line in stream:
                if line.startswith('[INFO GRT-0014] Routed nets: '):
                    counts.add(int(line.split()[-1]))
                if line.rstrip('\n') in ('M02_GRID_CONNECTED VDD 1', 'M02_GRID_CONNECTED VSS 1'):
                    connected.add(line.split()[1])
        if len(counts) != 1:
            raise ValueError('Ambiguous routed net population')
        net_counts.append(counts.pop())
        if connected != {'VDD', 'VSS'}:
            raise ValueError('Missing native supply connectivity check')
    if len(set(net_counts)) != 1:
        raise ValueError('Routed net population changed')
    deltas = {}
    for layer, original in baseline['resources'].items():
        adjusted = alternative['resources'][layer]
        if adjusted['original'] != original['original']:
            raise ValueError('Routing geometry changed at ' + layer)
        deltas[layer] = adjusted['available'] - original['available']
        if not clock_only and layer != 'li1' and deltas[layer] <= 0:
            raise ValueError('Capacity setting did not increase resources at ' + layer)
    spatial = {}
    for policy, item in outcomes.items():
        if 'report' not in item:
            continue
        report = checked(item['report'])
        snapshots, _ = congestion_snapshots(report.parent, include_hotspots=True, final_only=True)
        if len(snapshots) != 1 or snapshots[0]['sha256'] != item['report']['sha256']:
            raise ValueError('Missing final congestion marker report for ' + policy)
        spatial[policy] = snapshots[0]['hotspots']
    tiles = [{tuple(row['lowerLeftMicrons']) for row in group['topTiles']} for group in spatial.values()]
    shared = sorted(set.intersection(*tiles)) if len(tiles)==2 else []
    return dict(source=ref(receipt), iterations=iterations, routedNets=net_counts[0], arms=outcomes,
                markerHotspots=spatial, sharedTopMarkerTilesMicrons=shared,
                availableCapacityChangeByLayer=deltas, overflowReduction=baseline['overflow']-alternative['overflow'])


def probe(receipt, output, timeout, compare_clock_met2=False, iterations=1, clock_only=False, verify_only=False, *, single_clock=False):
    if not 1 <= iterations <= 60:
        raise ValueError("Iteration limit must be between 1 and 60")
    if iterations > 1:
        output = output / f"iterations-{iterations}"
    if verify_only and not output.is_dir():
        raise FileNotFoundError(f"No saved routing trials in {output}")
    output.mkdir(exist_ok=True, parents=True)
    with (output/'probe.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return run_trials(receipt, output, timeout, compare_clock_met2, iterations, clock_only, verify_only, single_clock=single_clock)


def next_trial(base):
    arm = base
    number = 1
    while (arm / 'timeout.json').is_file():
        marker = read(arm / 'timeout.json')
        if (marker['inputs'] != ref(arm / 'inputs.json')
                or marker['log'] != ref(arm / 'wrapper.log')
                or (arm / 'result.json').exists()):
            raise ValueError('Invalid routing timeout record')
        arm = base / f'retry-{number}'
        number += 1
    return arm


def run_trials(receipt, output, timeout, compare_clock_met2=False, iterations=1, clock_only=False, verify_only=False, *, single_clock=False):
    record = read(receipt)
    directory = receipt.parent
    source = saved_access_database(directory, record['branch'], receipt, record)
    inputs = record['inputs']
    native = checked(inputs['accessInputs']['native'])
    sdc = checked(inputs['accessInputs']['constraints'])
    lib = checked(inputs['accessInputs']['liberty'])
    executable = checked(inputs['accessInputs']['executable'])
    original = inputs['command']
    settings = dict(a.split('=',1) for a in original if '=' in a)
    if (settings['NUM_CORES']!='4' or settings['OPENROAD_EXE']!=str(executable) or settings['LIB_FILES']!=str(lib)
            or settings['PRE_GLOBAL_ROUTE_TCL']!=str(checked(inputs['supplyHook']))
            or checked(inputs['supplyHook'])!=Path(__file__).with_name('m02_checkpoint_clock_control.tcl').resolve()):
        raise ValueError('Probe requires the archived default met2 routing policy')
    variant = sdc.parent.relative_to(directory/'work/results')
    script = Path(__file__).with_suffix('.tcl').resolve()
    rails = checked(inputs['baseHook'])
    capacity = script.with_name('m02_full_routing_capacity.tcl')
    hooks = script.parent
    if iterations > 1:
        # Keep the archived single-pass script and its digest usable.
        template = script.read_text()
        option = '-congestion_iterations 1 '
        if template.count(option) != 1:
            raise ValueError('Unexpected global routing command in template')
        rendered = template.replace(option, f'-congestion_iterations {iterations} ')
        script = output / script.name
        if script.exists() and script.read_text() != rendered:
            raise ValueError('Stored routing script differs from requested iteration limit')
        if not script.exists():
            if verify_only:
                raise FileNotFoundError(script)
            script.write_text(rendered)
    outcomes = {}
    result_files = {}
    policies = ['full'] if clock_only else ['default', 'full']
    if compare_clock_met2 or clock_only:
        policies.append('full-clock-met2')
    if single_clock:
        policies = ['full-clock-met2']
    for policy in policies:
        arm = next_trial(output/policy)
        if verify_only and not (arm/'result.json').is_file():
            raise FileNotFoundError(f"Missing completed routing trial in {arm}")
        work = arm/'work'
        results = work/'results'/variant
        if verify_only:
            for archived in (results/'m02_saved_access.odb', results/'4_cts.sdc', arm/'inputs.json'):
                if not archived.is_file():
                    raise FileNotFoundError(archived)
        results.mkdir(exist_ok=True,parents=True)
        database = results/'m02_saved_access.odb'
        copy_checkpoint(source,database)
        copy_checkpoint(sdc,results/'4_cts.sdc')
        command = [f'WORK_HOME={work}' if arg.startswith('WORK_HOME=') else arg for arg in original]
        command = resumed_routing_command(command,script,native)
        inputs_file = arm/'inputs.json'
        plan = dict(source=ref(receipt),native=ref(native),script=ref(script),rails=ref(rails),
                    capacity=ref(capacity),policy=policy,command=command,workDatabase=ref(database),
                    constraints=ref(results/'4_cts.sdc'),liberty=ref(lib),executable=ref(executable))
        if iterations > 1:
            plan['iterations'] = iterations
        hook = capacity
        if policy == 'full-clock-met2':
            hook = hooks / 'm02_probe_clock_met2.tcl'
            plan['clockRoutingHook'] = ref(hook)
        if inputs_file.exists() and read(inputs_file)!=plan:
            raise ValueError('Probe inputs changed')
        if not inputs_file.exists():
            save(inputs_file,plan)
        report = arm/'congestion.rpt'
        log = arm/'wrapper.log'
        native_log = work/'logs'/variant/'5_1_grt.log'
        env = dict(os.environ,M02_PROBE_RAILS=str(rails),M02_PROBE_CAPACITY=str(hook),
                   M02_PROBE_POLICY="default" if policy == "default" else "full",
                   M02_PROBE_REPORT=str(report),PATH=str(directory/'locked-bin')+os.pathsep+os.environ['PATH'])
        outcome = arm/'result.json'
        native_complete = False
        if native_log.is_file():
            with native_log.open() as stream:
                native_complete = any(line.startswith('M02_CAPACITY_PASS_END ') for line in stream)
        if not outcome.exists() and not native_complete:
            try:
                run_stage(command,env,log,timeout)
            except subprocess.TimeoutExpired:
                # run_stage terminates and waits for the process group before raising.
                save(arm/'timeout.json', dict(inputs=ref(inputs_file),log=ref(log),timeoutSeconds=timeout))
                raise
        lines = routing_log_lines(native_log,routing_progress(native_log),4)
        for prefix, expected in [('read_db ',['read_db -hier '+str(database)]),
                                 ('read_sdc ',['read_sdc '+str(results/'4_cts.sdc')]),
                                 ('read_liberty ',['read_liberty '+str(lib)]),
                                 ('pin_access ',[]), ('set_global_routing_random ',['set_global_routing_random -seed '+settings['GRT_SEED']]),
                                 ('global_route ',[f'global_route -congestion_iterations {iterations} -congestion_report_iter_step 1 -verbose -congestion_report_file '+str(report)])]:
            if [line for line in lines if line.startswith(prefix)]!=expected:
                raise ValueError('Probe command differs: '+prefix)
        markers = [line for line in lines if line.startswith('M02_CAPACITY_ACCESS ')]
        end = [line for line in lines if line.startswith('M02_CAPACITY_PASS_END ')]
        adjustments = [line for line in lines if line.startswith('set_global_routing_layer_adjustment ')]
        full = 'set_global_routing_layer_adjustment met1-met5 0.0'
        clock_ranges = [line for line in lines if line.startswith('M02_CLOCK_RANGE ')]
        expected = ['M02_CLOCK_RANGE met3-met5', 'M02_CLOCK_RANGE met2-met5'] if policy == 'full-clock-met2' else []
        if clock_ranges != expected:
            raise ValueError('Unexpected native clock range readback')
        if len(markers)!=1 or (policy!='default') != (full in adjustments) or len(end)!=1:
            raise ValueError('Native execution differs from capacity probe plan')
        congestion = terminal_layer_congestion(native_log)
        total_rows = [int(match[1]) for line in lines if (match := re.fullmatch(
            r'Total\s+\d+\s+\d+\s+[\d.]+%\s+\d+\s*/\s*\d+\s*/\s*(\d+)', line.strip()))]
        if (end not in (['M02_CAPACITY_PASS_END 0'], ['M02_CAPACITY_PASS_END 1'])
                or (end == ['M02_CAPACITY_PASS_END 1']) != bool(congestion)
                or total_rows != [congestion['totalOverflow'] if congestion else 0]):
            raise ValueError('Unexpected global route status or terminal overflow')
        item = dict(plan=ref(inputs_file),nativeLog=ref(native_log),savedAccessCount=int(markers[0].split()[-1]),
                    resources=first_routing_resources(lines),overflow=congestion['totalOverflow'] if congestion else 0)
        if not item['resources'] or item['savedAccessCount']<=0:
            raise ValueError('Missing measured resources or access points')
        if congestion:
            item.update(byLayer=congestion['overflowByLayer'],report=ref(report))
        if outcome.exists() and read(outcome)!=item:
            raise ValueError('Recorded result differs from native log')
        if not outcome.exists():
            save(outcome,item)
        outcomes[policy]=item
        result_files[policy] = outcome
    if single_clock:
        return result_files['full-clock-met2']
    full = outcomes['full']
    if not clock_only:
        save(output/'comparison.json',compare_arms(receipt, dict(default=outcomes['default'], full=full), iterations))
    if compare_clock_met2 or clock_only:
        alternative = outcomes['full-clock-met2']
        validated = compare_arms(receipt, {'full': full, 'full-clock-met2': alternative}, iterations)
        clock_counts = []
        for item in (full, alternative):
            with checked(item['nativeLog']).open() as stream:
                counts = {int(match[1]) for line in stream if (match := re.fullmatch(
                    r'\[INFO GRT-0019\] Found (\d+) clock nets\.', line.rstrip('\n')))}
            if len(counts) != 1:
                raise ValueError('Missing or inconsistent clock net count')
            clock_counts.append(counts.pop())
        if clock_counts[0] <= 0 or clock_counts[0] != clock_counts[1]:
            raise ValueError('Clock net population changed')
        save(output/'clock-met2-comparison.json', dict(clockNets=clock_counts[0],
            source=ref(receipt), iterations=iterations, routedNets=validated['routedNets'],
            original=ref(result_files['full']), alternative=ref(result_files['full-clock-met2']),
            originalOverflow=full['overflow'], alternativeOverflow=alternative['overflow'],
            overflowReduction=full['overflow']-alternative['overflow'],
            originalByLayer=full.get('byLayer', {}), alternativeByLayer=alternative.get('byLayer', {})))


def compare_iterations(receipt, output, timeout, baseline, trial, verify_only):
    if not 1 <= baseline < trial <= 60:
        raise ValueError('Require a completed baseline and a higher limit within 1..60')
    baseline_path = probe(receipt, output, timeout, iterations=baseline, verify_only=True, single_clock=True)
    trial_path = probe(receipt, output, timeout, iterations=trial, verify_only=verify_only, single_clock=True)
    left, right = (read(path) for path in (baseline_path, trial_path))
    a, b = (read(checked(item['plan'])) for item in (left, right))
    for key in ('source', 'native', 'rails', 'capacity', 'clockRoutingHook', 'workDatabase', 'constraints', 'liberty', 'executable'):
        if a[key]['sha256'] != b[key]['sha256']:
            raise ValueError('Iteration trials differ in ' + key)
    if left['savedAccessCount'] != right['savedAccessCount'] or left['resources'] != right['resources']:
        raise ValueError('Iteration trials use different routing resources')
    populations = []
    for item in (left, right):
        routed = set()
        clocks = set()
        with checked(item['nativeLog']).open() as stream:
            for line in stream:
                if match := re.fullmatch(r'\[INFO GRT-0014\] Routed nets: (\d+)', line.rstrip('\n')):
                    routed.add(int(match[1]))
                elif match := re.fullmatch(r'\[INFO GRT-0019\] Found (\d+) clock nets\.', line.rstrip('\n')):
                    clocks.add(int(match[1]))
        if len(routed) != 1 or len(clocks) != 1 or min(routed | clocks) <= 0:
            raise ValueError('Missing or inconsistent routed net count')
        counts = [routed.pop(), clocks.pop()]
        populations.append(counts)
    if populations[0] != populations[1]:
        raise ValueError('Iteration trials used different net populations')
    folder = output / f'iterations-{trial}'
    destination = folder / f'clock-met2-versus-{baseline}-iterations.json'
    with (folder/'probe.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        save(destination, dict(source=ref(receipt), baseline=ref(baseline_path), trial=ref(trial_path),
                           iterationLimits=[baseline, trial], routedNets=populations[0][0],
                           clockNets=populations[0][1], savedAccessCount=left['savedAccessCount'],
                           overflow=[left['overflow'], right['overflow']],
                           overflowReduction=left['overflow']-right['overflow']))
    return destination


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--timeout',type=int,default=900)
    parser.add_argument('--compare-clock-met2', action='store_true')
    parser.add_argument('--iterations', type=int, default=1, metavar='1..60')
    parser.add_argument('--clock-only', action='store_true', help='Compare the two clock ranges at full capacity')
    parser.add_argument('--verify-only', action='store_true',
                        help='Require completed trials and rebuild comparisons from their native logs without starting OpenROAD')
    parser.add_argument('--compare-iterations', type=int, metavar='BASELINE',
                        help='Reuse a completed met2 clock trial and vary only its iteration limit')
    args=parser.parse_args()
    if args.compare_iterations is not None:
        if args.clock_only or args.compare_clock_met2:
            parser.error('--compare-iterations selects the full-capacity met2 clock policy')
        print(compare_iterations(args.receipt.resolve(),args.output.resolve(),args.timeout,args.compare_iterations,
                                 args.iterations,args.verify_only))
        raise SystemExit(0)
    probe(args.receipt.resolve(),args.output.resolve(),args.timeout,args.compare_clock_met2,args.iterations,args.clock_only,args.verify_only)
