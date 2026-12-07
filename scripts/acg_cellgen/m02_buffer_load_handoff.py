"""Run a sampled load-grid candidate through platform construction and Ibex."""
import argparse
import fcntl
import subprocess
import json
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_buffer_load_request import apply_grid, write_json, write_platform_candidate
from m02_verify_placement_slew_grid import checked_comparison, checked_table_metrics
from char_bridge import compare_metrics
from m02_kpex_equivalence import equivalent
from m02_ibex_finish_from_floorplan import checked
from m02_ibex_synthesis_from_export import verify_export
from m02_sample_latch import build_published_library, floorplan_from_library


def reproduce_measurement(reference, publication, config):
    first, second = load(reference), load(publication)
    a, b = first['artifacts'], second['artifacts']
    if any(result['accepted'] is not True or result['code'] != 'PASS' for result in (first, second)):
        raise ValueError('Both measurements must pass')
    for key in ('characterizationConditionsCanonicalJson', 'bridgeScriptSha256', 'scanLibcharScriptSha256'):
        if a[key] != b[key]:
            raise ValueError('Different BUF measurement settings: ' + key)
    nets = []
    ordered_ports = []
    for artifacts in (a, b):
        ex = load(artifacts['extractionEvidence'])
        net = checked(artifacts['extractedNetlist'])
        if (ex['status'] != 'PASS' or ex['extractionScope'] != 'parasitic-rc' or not ex['parasiticsIncluded']
                or ex['extractedNetlistSha256'] != artifacts['extractedNetlist']['sha256']
                or ex['gdsSha256'] != ref(checked(artifacts['gds']))['sha256']):
            raise ValueError('Extraction evidence differs from BUF measurement')
        header, = [line.split() for line in net.read_text().splitlines() if line.upper().startswith('.SUBCKT ')]
        if sorted(header[2:]) != sorted(ex['ports']):
            raise ValueError('Extracted ports differ from evidence')
        ordered_ports.append(header[1:])
        nets.append(net)
    if a['gds']['sha256'] != b['gds']['sha256'] or not equivalent(*nets):
        raise ValueError('Different buffer geometry or extracted circuit')
    summary = {}
    for method, table in [('directMetrics', 'directPathLiberty'), ('libcharxMetrics', 'scanLibcharLiberty')]:
        x, y = [checked_table_metrics(result, config, method, table) for result in (first, second)]
        if not compare_metrics(x, y)['accepted']:
            raise ValueError('Published BUF differs from the reference: ' + method)
        errors = {k: abs(x[k]-y[k])/max(abs(x[k]),abs(y[k])) if x[k] or y[k] else 0. for k in x}
        summary[method] = dict(metrics=len(x), exact=sum(e==0 for e in errors.values()),
                               maxRelativeDifference=max(errors.values()))
    return dict(reference=reference, publication=publication, measurements=summary,
                extractedNetlists=[a['extractedNetlist'], b['extractedNetlist']], subcircuitHeaders=ordered_ports)


def reference_measurement(candidate, *, existing_only=False):
    plan = read(candidate/'plan.json')
    request_file = candidate/'request.json'
    request = read(request_file)
    original = load(plan['originalRequest'])
    original_grid = original['scanLibcharConfig']
    apply_grid(original_grid, plan)
    if original != request:
        raise ValueError('Expanded request differs beyond its measured axes')
    base = load(plan['sourceMeasurement'])
    runtime = read(candidate/'platform-config.json')['charRuntime']
    producer = checked(runtime['charBridge'])
    checked(runtime['scanLibchar'])
    if 'gridComparison' in plan:
        receipt = checked(plan['gridComparison'])
        comparison = load(plan['gridComparison'])
        if comparison != checked_comparison(receipt.parent):
            raise ValueError('Archived two-axis comparison differs from both measured tables')
        grid_source = load(comparison['plan'])
        binding = comparison['measurement']
        artifacts = load(binding)['artifacts']
        if (grid_source['original'] != plan['originalRequest'] or grid_source['publication'] != plan['sourceMeasurement']
                or grid_source['observations'] != plan['report'] or load(grid_source['expanded']) != request
                or artifacts['bridgeScriptSha256'] != runtime['charBridge']['sha256']
                or artifacts['scanLibcharScriptSha256'] != runtime['scanLibchar']['sha256']):
            raise ValueError('Expanded measurement provenance differs from platform candidate')
        return binding
    mode = 'r' if existing_only else 'a'
    with (candidate/'reference-measurement.lock').open(mode) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out = candidate/'platform-runtime-measurement'
        attempt = 1
        while out.exists() and not (out/'result.json').is_file():
            attempt += 1
            out = candidate/f'platform-runtime-measurement-attempt-{attempt}'
        if not out.exists():
            if existing_only:
                raise ValueError('No completed independent BUF measurement for collection')
            subprocess.run([runtime['charInterpreter'], producer, '--input', request_file,
                            '--output', out, '--timeout', '900'], check=True)
        binding = ref(out/'result.json')
        measured = load(binding)
    artifacts = measured['artifacts']
    expected = json.loads(base['artifacts']['characterizationConditionsCanonicalJson'])
    del expected['loadDefinition']
    expected['loadFarads'] = plan['loadFarads']
    if (not measured['accepted'] or measured['code'] != 'PASS'
            or json.loads(artifacts['characterizationConditionsCanonicalJson']) != expected
            or artifacts['extractedNetlist'] != request['extractedNetlist']
            or artifacts['gds'] != request['gds']
            or artifacts['bridgeScriptSha256'] != runtime['charBridge']['sha256']
            or artifacts['scanLibcharScriptSha256'] != runtime['scanLibchar']['sha256']):
        raise ValueError('Independent measurement does not match the planned request')
    for method in ('directMetrics', 'libcharxMetrics'):
        previous = base['kpi_snapshot'][method]
        current = measured['kpi_snapshot'][method]
        anchor = {key: current[key] for key in previous if key in current}
        if not compare_metrics(previous, anchor)['accepted']:
            raise ValueError('Original measurement point was not reproduced')
    return binding


def check_selection(source, candidate, *, existing_only=False):
    plan = read(candidate/'plan.json')
    old_masters, old_site, _ = verify_export(source/'library')
    masters, site, files = verify_export(candidate/'library')
    if (masters, site) != (old_masters, old_site):
        raise ValueError('Candidate masters or placement site changed')
    old, new = [read(d/'library/export/library-manifest.json')['selection'] for d in (source, candidate)]
    if old['variables'] != new['variables']:
        raise ValueError('Candidate variables differ')
    previous = {cell['masterName']: cell for cell in old['cells']}
    observations = {}
    config = ref(candidate/'platform-config.json')
    catalog = read(candidate/'platform-refs.json')['catalog']
    for cell in new['cells']:
        name = cell['masterName']
        prior = previous[name]
        expected = config['sha256'] if name == masters['BUF'] else prior['configSha256']
        if cell['configSha256'] != expected or cell['catalogSha256'] != catalog['sha256']:
            raise ValueError('Unexpected selected configuration for ' + name)
        observations[name] = {key: cell[key]['sha256'] == prior[key]['sha256']
                              for key in ('gds', 'lef', 'liberty')}
    buf, = [c for c in new['cells'] if c['masterName'] == masters['BUF']]
    key = 'characterization'
    if plan['sourceMeasurement'] != previous[masters['BUF']]['evidence'][key]:
        raise ValueError('Candidate audit belongs to another source measurement')
    actual = load(buf['evidence'][key])
    grid = read(candidate/'request.json')['scanLibcharConfig']
    conditions = json.loads(actual['artifacts']['characterizationConditionsCanonicalJson'])
    if (actual['accepted'] is not True or actual['code'] != 'PASS'
            or actual['artifacts']['scanLibcharLiberty']['sha256'] != buf['liberty']['sha256']
            or conditions['slewSeconds'] != grid['slewSeconds']
            or conditions['loadFarads'] != plan['loadFarads']):
        raise ValueError('Published BUF differs from the measured grid')
    reference = reference_measurement(candidate, existing_only=True) if existing_only else reference_measurement(candidate)
    comparison = reproduce_measurement(reference, buf['evidence'][key], grid)
    return dict(measurement=buf['evidence'][key], library=ref(files['liberty']), comparison=comparison,
                slewSeconds=conditions['slewSeconds'], loadFarads=conditions['loadFarads'], matchingViewDigests=observations)


def verify_recorded_grid(candidate, audit):
    recorded = read(candidate/'selected-load-grid.json')
    expected = audit
    if 'slewSeconds' not in recorded and 'gridComparison' not in read(candidate/'plan.json'):
        # Early load-only receipts predate the explicit slew axis.
        expected = {key: value for key, value in audit.items() if key != 'slewSeconds'}
    if recorded != expected:
        raise ValueError('Selected buffer grid differs from the verified export')


def prepare_grid_candidate(source, candidate, directory):
    receipt = directory/'expanded-grid-comparison.json'
    comparison = read(receipt)
    if comparison != checked_comparison(directory):
        raise ValueError('Archived two-axis comparison differs from the measured grid')
    provenance = load(comparison['plan'])
    request = load(provenance['expanded'])
    plan = dict(originalRequest=provenance['original'], sourceMeasurement=provenance['publication'],
                report=provenance['observations'], gridComparison=ref(receipt),
                originalSlews=provenance['originalSlews'], originalLoads=provenance['originalLoads'],
                slewSeconds=comparison['slewSeconds'], loadFarads=comparison['loadFarads'])
    selected = read(source/'selected-load-grid.json')
    if selected['measurement'] != plan['sourceMeasurement']:
        raise ValueError('Measured buffer is from another baseline')
    candidate.mkdir(exist_ok=True, parents=True)
    with (candidate/'prepare-grid.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name, obj in [('plan', plan), ('request', request)]:
            path = candidate/(name+'.json')
            if path.exists() and read(path) != obj:
                raise ValueError('Candidate already contains a different ' + name)
        write_json(candidate/'plan.json', plan)
        write_json(candidate/'request.json', request)
        write_platform_candidate(source/'platform-refs.json', request, plan, candidate)
        reference_measurement(candidate)


def verify_grid_baseline(source, candidate):
    plan = read(candidate/'plan.json')
    masters = read(source/'sampled-library.json')['masters']
    selected = read(source/'library/export/library-manifest.json')['selection']['cells']
    buf, = [cell for cell in selected if cell['masterName'] == masters['BUF']]
    if buf['evidence']['characterization'] != plan['sourceMeasurement']:
        raise ValueError('Baseline BUF measurement differs from the source of the candidate grid')
    return plan


def observed_seed(source, plan):
    from m02_architecture_doe import pair_directory
    from m02_sampled_ibex_pairs import assigned_pairs
    from m02_ibex_finish_from_floorplan import paired_settings
    observation = load(plan['report'])
    if not {'database','sourceReport','library','measurement'} <= observation.keys():
        raise ValueError('Observed-seed execution requires a placement slew/load report')
    checked(observation['library'])
    checked(observation['measurement'])
    database = checked(observation['database'])
    report = checked(observation['sourceReport'])
    handoff, _, assignments = assigned_pairs(source)
    inputs = load(handoff['inputs'])
    if observation['library'] != inputs['views']['liberty'] or observation['measurement'] != plan['sourceMeasurement']:
        raise ValueError('Placement observations belong to a different buffer or backend library')
    for request, pair in assignments:
        directory = pair_directory(source,handoff)/f"seed-{pair['seed']}"/'research'
        results = directory/'work/results'
        if not database.is_relative_to(results):
            continue
        variant = database.parent.relative_to(results)
        if database.name!='3_4_place_resized.odb' or report!=directory/'work/reports'/variant/'3_resizer.rpt':
            raise ValueError('Observed database and report differ from the assigned resize stage')
        settings, expected = paired_settings(inputs,request)
        if read(directory/'pair-settings.json') != dict(expected,resolved=settings):
            raise ValueError('Observed placement uses different seed settings')
        return pair['seed']
    raise ValueError('No assigned seed produced the observed placement')


def advance(source, candidate, seed, library_only=False, *, use_observed_seed=False):
    source, candidate = source.resolve(), candidate.resolve()
    original = read(source/'sampled-library.json')
    if ref(source/'library/receipt.json') != original['receipt'] or source == candidate:
        raise ValueError('Expected a distinct candidate and a verified baseline')
    plan = verify_grid_baseline(source,candidate)
    source_file = candidate/'buffer-grid-source.json'
    binding = ref(source/'sampled-library.json')
    if source_file.exists() and read(source_file) != binding:
        raise ValueError('Buffer grid already belongs to another source library')
    write_json(source_file, binding)
    if use_observed_seed:
        seed = observed_seed(source,plan)
    previous = read(source/'latch-admission.json')
    design = previous['design']
    load(design)
    measurement = dict(point=original['point'], variables=original['variables'], design=design)
    group = load(original['admission'])['point']['preparation']['groupId']
    library = candidate/'library'
    build_published_library(candidate, candidate, candidate/'platform-refs.json', measurement,
                            {}, group, library_only=True, verify_pins=True)
    audit = check_selection(source, candidate)
    receipt = candidate/'selected-load-grid.json'
    if receipt.exists():
        verify_recorded_grid(candidate, audit)
    else:
        write_json(receipt, audit)
    from m02_campaign_workflow import collect_after_stage
    campaign = checked(design).parent
    with collect_after_stage(campaign, True):
        if library_only:
            return
        expected = dict(measurement=audit['measurement'],
                        inputSlewNs=[float(format(v*1e9, '.12g')) for v in audit['slewSeconds']],
                        outputLoadPf=[float(format(v*1e12, '.12g')) for v in audit['loadFarads']])
        floorplan_from_library(candidate, measurement, library, expected_buffer_domain=expected)
    if seed is not None:
        with collect_after_stage(campaign, True):
            from m02_sampled_ibex_pairs import assigned_pairs
            from m02_campaign_workflow import execute_floorplan, floorplan_resume_command
            handoff, _, assignments = assigned_pairs(candidate)
            sample, = [row for row, _ in assignments if row['seed'] == seed]
            operation = floorplan_resume_command(candidate, handoff, sample)
            execute_floorplan(candidate, handoff, sample, None, operation)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    seeds = parser.add_mutually_exclusive_group()
    seeds.add_argument('--seed', type=int, choices=(1, 2, 3))
    seeds.add_argument('--observed-seed', action='store_true',help='Run both libraries at the seed of the measured placement grid')
    parser.add_argument('--grid-measurement', type=Path)
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument('--prepare-only', action='store_true')
    stages.add_argument('--library-only', action='store_true')
    args = parser.parse_args()
    if args.baseline.resolve() == args.candidate.resolve():
        parser.error('Choose a distinct candidate directory')
    if (args.seed or args.observed_seed) and (args.prepare_only or args.library_only):
        parser.error('A seed requires the Ibex stage')
    if args.grid_measurement:
        prepare_grid_candidate(args.baseline, args.candidate, args.grid_measurement.resolve())
    if args.prepare_only:
        reference_measurement(args.candidate)
        raise SystemExit(0)
    advance(args.baseline, args.candidate, args.seed, args.library_only,use_observed_seed=args.observed_seed)
