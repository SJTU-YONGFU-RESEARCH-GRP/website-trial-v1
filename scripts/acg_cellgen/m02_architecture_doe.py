"""Plan M02 paired Ibex experiments and optionally submit their cell workflows."""

import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlsplit


def create_design(design_seed, run_seeds):
    if len(run_seeds) != 3 or len(set(run_seeds)) != 3:
        raise ValueError("Supply three distinct implementation seeds")
    if any(type(seed) is not int or not 0 <= seed <= 2147483647 for seed in run_seeds):
        raise ValueError("Physical seeds must be integers between 0 and 2147483647")
    rng = random.Random(design_seed)
    factors = list(itertools.product((7, 9), (1, 2), (0, 1), ("fold", "interdigit")))
    # Each of the sixteen discrete combinations occurs once in each third
    # of the voltage-threshold range, with one point per continuous stratum.
    points = []
    for band in range(3):
        assignments = factors.copy()
        rng.shuffle(assignments)
        for index, (height, access, phase, arrangement) in enumerate(assignments):
            stratum = band * len(factors) + index
            scale = 0.95 + (stratum + rng.random()) * 0.10 / 48
            points.append({
                "pointId": f"m02-{stratum + 1:02d}",
                "variables": {"cell_height_tracks": height, "pin_access_count": access,
                              "pin_offset_phase": phase, "tx_arrangement": arrangement,
                              "vth0Scale": scale},
            })
    rng.shuffle(points)
    runs = [{"pointId": p["pointId"], "seed": seed} for p in points for seed in run_seeds]
    return {"schemaVersion": "dtco.m02-architecture-design.v1", "designSeed": design_seed,
            "branches": ["reference", "treatment"], "points": points, "pairs": runs}


def completed_resize_checks(report):
    """Read the stage's constraint summary once detailed placement has started."""
    from m02_7t_dff_catalog import ref
    values = {}
    keys = {'max slew violation count':'slewViolations','max cap violation count':'capacitanceViolations',
            'max fanout violation count':'fanoutViolations','worst slack max':'worstSetupSlackNs'}
    with report.open() as stream:
        for line in stream:
            label, _, value = line.strip().rpartition(' ')
            if label in keys:
                key = keys[label]
                if key in values:
                    raise ValueError('Duplicate resize summary entry: '+label)
                values[key] = float(value) if label=='worst slack max' else int(value)
    if set(values)!=set(keys.values()):
        raise ValueError('Incomplete resize summary in '+str(report))
    return dict(report=ref(report), **values)


def placement_progress(log, *, pending=False):
    """Extract the OpenROAD legalization tables from a placement or CTS attempt log."""
    passes = []
    collecting = False
    buffers = []
    native_stage = {}
    buffer_repairs = {}
    hold_repair = {}
    reading_hold_table = False
    unresolved_hold = False
    hold_buffer_limit = False
    with log.open(errors='replace') as stream:
        for line in stream:
            if pending and not line.endswith('\n'):
                break
            if line.startswith('Running '):
                active = re.fullmatch(r'Running (\w+\.tcl), stage (3_\d+_\w+)',line.strip())
                native_stage = {'nativePlacementStage':dict(script=active[1],name=active[2])} if active else {}
            stage_name = native_stage.get('nativePlacementStage', {}).get('name')
            if stage_name and line.startswith('[INFO RSZ-'):
                io = re.fullmatch(r'\[INFO RSZ-00(?:27|28)\] Inserted (\d+) \S+ (input|output) buffers\.',line.strip())
                violations = re.fullmatch(r'\[INFO RSZ-0036\] Found (\d+) capacitance violations\.',line.strip())
                repair = re.fullmatch(r'\[INFO RSZ-0038\] Inserted (\d+) buffers in (\d+) nets\.',line.strip())
                if io or violations or repair:
                    summary = buffer_repairs.setdefault(stage_name, {})
                    if io:
                        key = io[2]+'Buffers'
                        summary[key] = summary.get(key, 0) + int(io[1])
                    if violations:
                        summary.setdefault('capacitanceViolationCounts', []).append(int(violations[1]))
                    if repair:
                        summary.setdefault('insertions', []).append(dict(buffers=int(repair[1]), nets=int(repair[2])))
            if line.startswith('[INFO RSZ-0046]'):
                endpoints = re.fullmatch(r'\[INFO RSZ-0046\] Found (\d+) endpoints with hold violations\.', line.strip())
                if endpoints:
                    hold_repair = dict(initialViolatingEndpoints=int(endpoints[1]))
                    reading_hold_table = False
            if hold_repair and line.lstrip().startswith('Iteration |'):
                reading_hold_table = [field.strip() for field in line.split('|')] == [
                    'Iteration', 'Resized', 'Buffers', 'Cloned Gates', 'Area', 'WNS', 'TNS', 'Endpoint']
            if reading_hold_table:
                row = [field.strip() for field in line.split('|')]
                if len(row) == 8 and row[0] in ('0', 'final') and row[2].isdecimal():
                    try:
                        worst, total = float(row[5]), float(row[6])
                    except ValueError:
                        continue
                    key = 'initial' if row[0] == '0' else 'final'
                    hold_repair[key] = dict(buffers=int(row[2]), worstSlack=worst,
                                            totalNegativeSlack=total, endpoint=row[7])
                    if key == 'final':
                        reading_hold_table = False
            inserted = re.search(r'\[INFO RSZ-0032\] Inserted (\d+) hold buffers\.',line)
            if inserted:
                buffers.append(int(inserted[1]))
            if line.strip() == '[WARNING RSZ-0066] Unable to repair all hold violations.':
                unresolved_hold = True
            if buffers and unresolved_hold and line.strip() == '[ERROR RSZ-0060] Max buffer count reached.':
                hold_buffer_limit = True
            if line.split()==['Iteration','|','Violations','|','Cells','|','Sites']:
                passes.append({})
                collecting = True
                continue
            if not collecting or not line.strip() or set(line.strip())=={'-'}:
                continue
            phase = re.fullmatch(r'Negotiation phase (\d+): isolation point active, \d+ iterations\.',line.strip())
            if phase and passes[-1]:
                passes[-1]['latestPhase'] = int(phase[1])
                continue
            fields = [v.strip() for v in line.split('|')]
            if len(fields)!=4 or not all(value.isascii() and value.isdecimal() for value in fields):
                collecting = False
                continue
            iteration, violations, cells, sites = map(int,fields)
            point = dict(iteration=iteration,violations=violations,illegalCells=cells,illegalSites=sites)
            if not passes[-1]:
                passes[-1].update(first=point,bestPlacement=point,latestPhase=1)
            best = passes[-1]['bestPlacement']
            if (cells,sites)<(best['illegalCells'],best['illegalSites']):
                passes[-1]['bestPlacement']=point
            passes[-1]['last']=point
    if hold_repair:
        native_stage['holdRepair'] = hold_repair
    if hold_buffer_limit:
        native_stage['holdBufferLimitReached'] = True
    if buffer_repairs:
        native_stage['bufferRepairsByStage'] = buffer_repairs
    return dict(placementPasses=[p for p in passes if p],insertedHoldBuffers=buffers,**native_stage)


def publish_baseline_comparison(result, report):
    """Publish once across both the normal runner and checkpoint collection."""
    with tempfile.NamedTemporaryFile(dir=result.parent) as pending:
        pending.write((json.dumps(report, indent=2)+'\n').encode())
        pending.flush()
        try:
            os.link(pending.name, result)
        except FileExistsError:
            if json.loads(result.read_bytes()) != report:
                raise ValueError('Existing baseline comparison differs: '+str(result))


def recommends_full_capacity(lines):
    advice = '[WARNING GRT-0704] Try reduce the layer adjustment from 20% to 0%'
    congested = '[ERROR GRT-0116] Global routing finished with congestion.'
    return any(line.startswith(congested) and advice in lines[:index] for index,line in enumerate(lines))


def exhausted_congestion(command, progress):
    rounds = progress.get('globalCongestion', {})
    return (progress.get('lastToolError', '').startswith('[ERROR GRT-0116] Global routing finished with congestion.')
            and [arg for arg in command if arg.startswith('NUM_CORES=')] == ['NUM_CORES=1']
            and rounds.get('round', 0) > 1 and bool(rounds.get('disabledNdrNets'))
            and rounds.get('iterationLimit', 0) > 0 and rounds.get('iteration') == rounds['iterationLimit'])


def congestion_timeout(receipt, progress, lines):
    limit = receipt.get('timeoutSeconds')
    command = receipt['command']
    rounds = progress.get('globalCongestion',{})
    last = next((line for line in reversed(lines) if line.strip()),'')
    return (type(limit) is int and limit>0 and receipt.get('timeoutKind')=='total'
            and receipt.get('expiredAfterSeconds')==limit
            and receipt.get('reason')==str(subprocess.TimeoutExpired(command,limit))
            and [arg for arg in command if arg.startswith('NUM_CORES=')]==['NUM_CORES=1']
            and rounds.get('round',0)>1 and bool(rounds.get('disabledNdrNets'))
            and last==f"[INFO GRT-0102] Start extra iteration {rounds['iteration']}/{rounds['iterationLimit']}")


def pair_directory(root, handoff=None):
    """Keep research work for a corrected placement stream separate from older runs."""
    if handoff is None:
        path = root/'sampled-ibex-floorplan.json'
        handoff = json.loads(path.read_bytes()) if path.is_file() else {}
    inputs = handoff.get('inputs', {})
    parent = Path(inputs.get('path', '')).parent.parent.name
    if parent.startswith('ibex-stream-'):
        digest = parent[len('ibex-stream-'):]
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise ValueError('Invalid placement stream directory')
        return root/('sampled-ibex-pairs-'+digest)
    return root/'sampled-ibex-pairs'


def research_attempt(research, floorplan, library, point, seed):
    """Identify the first unfinished stage and authenticate any terminal failure."""
    from m02_7t_dff_catalog import load, read, ref
    from m02_ibex_finish_from_floorplan import checked
    settings_file = research/'pair-settings.json'
    if not settings_file.exists():
        return dict(state='awaiting-start')
    settings = read(settings_file)
    sample = settings['sample']
    if (settings['seed'] != seed or sample['seed'] != seed or sample['point'] != point
            or settings['reference'] != sample['reference'] or load(sample['reference'])['seed'] != seed):
        raise ValueError('Research settings differ from the assigned point or seed')
    from m02_ibex_finish_from_floorplan import PHYSICAL_STAGES
    variant = None
    previous_command = []
    progress = {}
    for stage, product in PHYSICAL_STAGES:
        receipt_path = research/(stage+'.json')
        if receipt_path.exists():
            try:
                receipt = read(receipt_path)
                if (receipt['source']!=floorplan['floorplan'] or receipt['pointId']!=point['pointId']
                        or receipt['variables']!=point['variables'] or receipt['admission']!=library['admission']):
                    raise ValueError('Stage receipt belongs to another experiment')
                command = receipt['command']
                if command[-1]!=stage or any(
                    [arg for arg in command if arg.startswith(key+'=')]!=[key+'='+value]
                    for key,value in dict(WORK_HOME=str(research/'work'),GPL_RANDOM_SEED=str(seed),
                                          GRT_SEED=str(seed),OR_SEED=str(seed)).items()):
                    raise ValueError('Stage receipt belongs to another command or seed')
                if variant is None:
                    layout = load(floorplan['floorplan'])
                    results = Path(layout['source']['path']).parent/'work/results'
                    variant = Path(layout['database']['path']).parent.relative_to(results)
                path = research/'work/results'/variant/product
                if Path(receipt['output']['path'])!=path or checked(receipt['output'])!=path:
                    raise ValueError('Stage output differs from expected checkpoint')
                if stage=='place':
                    from m02_ibex_finish_from_floorplan import verify_placement_constraints
                    source_sdc = ref(Path(layout['database']['path']).with_name('2_1_floorplan.sdc'))
                    if layout.get('constraints',source_sdc)!=source_sdc:
                        raise ValueError('Floorplan timing constraints changed')
                    verify_placement_constraints(path.parent,source_sdc,require_final=True,require_placed=True)
                if stage=='cts':
                    from m02_finish_replayed_pair import verify_cts_constraints
                    verify_cts_constraints(path.with_name('3_place.sdc'),path.with_name('4_cts.sdc'))
            except (OSError,ValueError,KeyError,TypeError,IndexError) as error:
                return dict(state='failed',stage=stage,check='checkpoint-verification',
                            receipt=ref(receipt_path),reason=str(error),**progress)
            previous_command = command
            progress["lastVerifiedCheckpoint"] = dict(stage=stage, database=receipt["output"])
            continue
        logs = [p for p in research.glob(stage+'-*.log') if p.stem.split('-')[-1].isdigit()]
        if not logs:
            return dict(state='awaiting-stage', stage=stage, **progress)
        log = max(logs, key=lambda p:int(p.stem.split('-')[-1]))
        attempt = dict(stage=stage, attempt=log.name, **progress)
        failure = log.with_suffix('.json')
        if stage in ('grt','route'):
            from m02_finish_replayed_pair import routing_progress
            attempt['routingProgress'] = routing_progress(log,current_pass=True)
        if not failure.exists():
            if stage in ('place', 'cts'):
                attempt['placementProgress']=placement_progress(log,pending=True)
            active = attempt.get('placementProgress',{}).get('nativePlacementStage')
            if stage == 'place' and active:
                layout = load(floorplan['floorplan'])
                results = Path(layout['source']['path']).parent/'work/results'
                variant = Path(layout['database']['path']).parent.relative_to(results)
                previous_command = layout['command']
                target = active['script'], active['name']+'.json'
                report = research/'work/reports'/variant/'3_resizer.rpt'
                if active['name']=='3_5_place_dp' and report.is_file():
                    try:
                        attempt['placementProgress']['completedResizeChecks']=completed_resize_checks(report)
                    except ValueError as error:
                        attempt['placementProgress']['resizeReportError']=str(error)

            else:
                target = {'cts':('cts.tcl','4_1_cts.json'), 'grt':('global_route.tcl','5_1_grt.json'),
                          'route':('detail_route.tcl','5_2_route.json')}.get(stage)
            if target and variant is not None:
                from m02_sampled_routing_recovery import find_router
                executable = [arg.split('=',1)[1] for arg in previous_command if arg.startswith('OPENROAD_EXE=')]
                threads = [arg.split('=',1)[1] for arg in previous_command if arg.startswith('NUM_CORES=')]
                if len(executable) == len(threads) == 1:
                    script, metrics = target
                    worker = find_router(Path(executable[0]), threads[0], script,
                                         research/'work/logs'/variant/metrics, attempt_log=log)
                    if worker:
                        return dict(state='running', worker=worker, **attempt)
            return dict(state='attempt-recorded', **attempt)
        receipt = read(failure)
        cmd = receipt['command']
        if (receipt['status'] != 'failed' or receipt['stage'] != stage or receipt['pointId'] != point['pointId']
                or receipt['variables'] != point['variables'] or receipt['source'] != floorplan['floorplan']
                or receipt['admission'] != library['admission'] or checked(receipt['log']) != log
                or cmd[-1] != stage):
            raise ValueError('Failure receipt differs from the research attempt')
        for key, value in dict(WORK_HOME=str(research/'work'), GPL_RANDOM_SEED=str(seed),
                               GRT_SEED=str(seed), OR_SEED=str(seed)).items():
            if [arg for arg in cmd if arg.startswith(key+'=')] != [key+'='+value]:
                raise ValueError('Failed command belongs to another work directory or implementation seed')
        attempt.update(state='failed', receipt=ref(failure), log=receipt['log'])
        if receipt.get('reason'):
            attempt['reason'] = receipt['reason']
        if stage=='grt' and 'check' not in receipt:
            lines = log.read_text().splitlines()
            if recommends_full_capacity(lines) or exhausted_congestion(cmd, attempt['routingProgress']):
                attempt['capacityRecovery'] = dict(error='GRT-0116',layerAdjustmentPercent=0,log=receipt['log'])
            elif congestion_timeout(receipt,attempt['routingProgress'],lines):
                attempt['capacityRecovery'] = dict(reason='global-congestion-timeout',layerAdjustmentPercent=0,
                                                   log=receipt['log'])
            else:
                progress = attempt['routingProgress']
                limit = receipt.get('timeoutSeconds')
                if (type(limit) is int and limit>0
                        and receipt.get('reason') in {str(subprocess.TimeoutExpired(cmd,t)) for t in (limit,1800)}
                        and [arg for arg in cmd if arg.startswith('NUM_CORES=')]==['NUM_CORES=1']
                        and not any(arg.startswith('VIA_IN_PIN_MIN_LAYER=') for arg in cmd)
                        and progress.get('pinAccessStarted') and not progress['pinAccessComplete']
                        and progress.get('processedInstancePatterns',0)>0):
                    attempt['pinAccessRecovery'] = dict(reason='pin-access-timeout',threads=4,
                                                        viaInPinMinLayer='met2',log=receipt['log'])
        if receipt.get('check')=='output-verification':
            attempt.update(check=receipt['check'],outputPath=receipt['outputPath'],reason=receipt['reason'])
        if stage in ('place', 'cts'):
            attempt['placementProgress']=placement_progress(log)
        return attempt
    return dict(state='awaiting-result', **progress)


def campaign_measurements(directory):
    """Find completed measurement manifests at the campaign's per-point level."""
    if not directory.is_dir():
        raise ValueError("Campaign directory does not exist: " + str(directory))
    return sorted(path.parent for path in directory.glob("*/measurement.json") if path.is_file())


def collected_campaign_roots(directory):
    roots = campaign_measurements(directory)
    for folder in ('library-latch-archived-v1', 'library-latch-v1', 'library-inv-solver-60s', 'library-interdigit-archived-pex'):
        for admission in directory.glob('*/'+folder+'/latch-admission.json'):
            if not admission.is_file():
                continue
            root = admission.parent
            if folder == 'library-latch-archived-v1' and any(
                    (root.parent/replacement/'latch-admission.json').is_file()
                    for replacement in ('library-inv-solver-60s', 'library-interdigit-archived-pex')):
                continue
            roots.append(root)
    return sorted(roots)


def routed_library_measurement(root, publication_index=None, *, ancestors=()):
    """Reopen all three measured sequential publications of a routed-library admission."""
    from m02_7t_dff_catalog import read, load, ref
    from m02_ibex_finish_from_floorplan import checked
    from m02_verify_latch_publication import check
    handoff = read(root/"latch-admission.json")
    if (root/'selected-load-grid.json').is_file():
        from m02_buffer_load_handoff import check_selection, verify_grid_baseline, verify_recorded_grid
        root = root.resolve()
        if root in ancestors:
            raise ValueError('Cyclic buffer grid provenance')
        binding = root/'buffer-grid-source.json'
        if binding.is_file():
            source_file = checked(read(binding)).resolve()
            if source_file.name != 'sampled-library.json':
                raise ValueError('Unexpected source library manifest')
            source = source_file.parent
        else:
            source = next((p for p in root.parents if (p/'sampled-library.json').is_file()), None)
            if source is None:
                raise ValueError('Buffer grid has no baseline library')
        verify_grid_baseline(source, root)
        baseline = (read(source/'measurement.json') if (source/'measurement.json').is_file()
                    else routed_library_measurement(source, publication_index, ancestors=(*ancestors, root)))
        if (baseline['point'], baseline['design']) != (handoff['point'], handoff['design']):
            raise ValueError('Buffer grid belongs to another baseline design point')
        sampled_library_export(source, baseline)
        audit = check_selection(source, root, existing_only=True)
        verify_recorded_grid(root, audit)
        return dict(baseline, bufferGrid=dict(sourceLibrary=ref(source/'sampled-library.json'),
                    selectedGrid=ref(root/'selected-load-grid.json')))
    selected = {}
    sample_file = root.parent/"dff-publications.json"
    sample = read(sample_file) if sample_file.is_file() else None
    if sample and sample["point"]!=handoff["point"]:
        raise ValueError("Routed DFF handoff belongs to a different point")
    for folder, function in (("platform-latch-v1","LATCH_N"),("platform-dff-reset-v1","DFF_RESET"),
                             ("platform-dff-set-v1","DFF_SET")):
        if "dualPublications" in handoff:
            if not selected:
                design_path=checked(handoff['design'])
                point=handoff['point']
                if publication_index is None:
                    from m02_campaign_workflow import index
                    rows = index(design_path,design_path.parent,selected_point=point)
                    if ref(design_path)['sha256'] != handoff['design']['sha256']:
                        raise ValueError('Campaign design changed while checking cell publications')
                else:
                    rows = publication_index(design_path,handoff['design']['sha256'])
                expected = rows[point]['publishedCells']
                if root.name=='library-inv-solver-60s':
                    from m02_sample_access_inverter import recovery_publication
                    inverter=recovery_publication(design_path.parent,point)
                    if inverter is None or root.parent != design_path.parent/(point+'-dual-library'):
                        raise ValueError('Recovered library lacks the failed native generations')
                    expected=dict(expected,INV=ref(inverter))
                if (set(expected)!={'INV','NAND2','BUF','DFF_RESET','DFF_SET','LATCH_N','TIEHI','TIELO'}
                        or handoff['dualPublications']!=expected):
                    raise ValueError('Dual library does not match the eight sampled publications')
            publication=load(handoff['dualPublications'][function])
        elif sample and function!="LATCH_N":
            publication = load(sample["cells"][function]["publication"])
        else:
            publication = read(root.parent/folder/"publication.json")
        receipt = load(publication["workflow"])
        verified = load(publication["verified"])
        entry = publication["entry"]
        if (entry["function"] != function or receipt["cell"] != entry["id"]
                or receipt["catalog"] != publication["catalog"] or receipt["design"] != handoff["design"]
                or receipt["pointId"] != handoff["point"] or receipt["cell"] != verified["cell"]
                or receipt["workflow"]["status"] != "awaiting-qualification"
                or [stage["status"] for stage in receipt["workflow"]["stages"]] != ["succeeded"]*5):
            raise ValueError("Routed publication differs from the admitted sample: "+function)
        if function == "LATCH_N":
            workflow = checked(publication["workflow"]).parent
            producer = (checked(publication["producerManifest"]).parent if "producerManifest" in publication
                        else workflow.parent/"producer")
            if (handoff["workflow"] != publication["workflow"] or handoff["verified"] != publication["verified"]
                    or check(workflow,producer) != verified):
                raise ValueError("Routed latch verification differs from the admission")
        else:
            catalog = load(publication["catalog"])
            member, = [item for item in catalog["cells"] if item["id"] == receipt["cell"]]
            if member != entry or receipt["configSha256"] != entry["config"]["sha256"]:
                raise ValueError("Routed trigger refers to a different catalog entry")
            artifacts = {item["role"]: item for stage in receipt["workflow"]["stages"] for item in stage["artifacts"]}
            storage = Path(receipt["storageRoot"]).resolve(strict=True)
            for role in ("gds","lef","liberty"):
                artifact = artifacts[role]
                path = (storage/artifact["relativePath"]).resolve(strict=True)
                if (storage not in path.parents or artifact["sha256"] != verified[role]
                        or artifact["storedSha256"] != verified[role]):
                    raise ValueError("Routed trigger artifact differs from published measurement: "+role)
                checked(dict(path=str(path),sha256=verified[role]))
            for role in ("timing","leakage"):
                checked(verified[role])
        selected[function] = receipt["identity"]["variables"]
    if any(v != selected["LATCH_N"] for v in selected.values()):
        raise ValueError("Routed masters belong to different experiments")
    return dict(point=handoff["point"], design=handoff["design"], variables=selected["LATCH_N"])


def prepared_campaign_points(directory, design):
    """Verify the inputs staged by --prepare-only without counting measurements."""
    from m02_7t_dff_catalog import load, read, ref
    from dff_producer_request import verify
    from m02_sample_dff_requests import supports_geometry

    points = {p['pointId']: p['variables'] for p in design['points']}
    prepared = {}
    for path in sorted(directory.glob('*/prepared-dff-inputs.json')):
        record = read(path)
        point = record['point']
        variables = record['variables']
        origin = load(record['design'])
        original, = [p for p in origin['points'] if p['pointId']==point]
        marker = read(path.parent/'sample-inputs.json')
        if (point in prepared or not supports_geometry(variables) or variables!=points.get(point) or variables!=original['variables']
                or origin['catalog']!=record['catalog']
                or marker!={k:record[k] for k in ('point','variables','catalog','design')}):
            raise ValueError('Staged DFF inputs differ from the selected design point: '+point)
        manifest = load(record['modelManifest'])
        scale = str(variables['vth0Scale'])
        if (record['modelManifest']!=ref((path.parent/'model/variant-manifest.json').resolve())
                or str(manifest['scale'])!=scale or set(record['cells'])!={'DFF_RESET','DFF_SET'}):
            raise ValueError('Incomplete DFF inputs or incompatible threshold: '+point)
        catalog = load(record['catalog'])
        for kind, binding in record['cells'].items():
            request = load(binding)
            variant = request['sourceProvenance']['thresholdVariant']
            entry, = [c for c in catalog['cells'] if c['height']==variables['cell_height_tracks']
                      and c['charCategory']=='sequential' and c['function']==kind]
            config = load(entry['config'])
            nominal = load(config['charRuntime']['coordinateTemplates']['0.95'])['sourceProvenance']['thresholdVariant']['sourceRequest']
            if (binding!=ref((path.parent/kind/'request.base.json').resolve()) or request['function']!=kind
                    or variant['sourceRequest']!=nominal or variant['scale']!=scale
                    or variant['platformManifest']!=record['modelManifest']
                    or request['extractedNetlist']['sha256']!=config['cell']['pex']['sha256']):
                raise ValueError('Staged request differs from the selected physical cell: '+point+' '+kind)
            verify(request)
        prepared[point] = ref(path.resolve())
    return prepared


def sampled_library_export(root, measurement):
    from m02_7t_dff_catalog import read, ref
    from m02_ibex_finish_from_floorplan import checked
    from m02_ibex_synthesis_from_export import verify_export
    point_id = measurement["point"]
    admission_summary = None
    export_dir = None
    admitted = root/"latch-admission.json"
    if admitted.is_file():
        handoff = read(admitted)
        record = read(checked(handoff["admission"]))
        prep = record["point"]["preparation"]
        if (handoff["point"] != point_id or handoff["design"] != measurement["design"]
                or record["point"]["pointId"] != point_id or prep["variables"] != measurement["variables"]
                or record["repeatId"] != prep["id"] or len(prep["items"]) != 8
                or {item["master"] for item in prep["items"]} !=
                   {"inv","nand2","buf","tiehi","tielo","latch_n","dff_reset","dff_set"}):
            raise ValueError("Library admission belongs to a different sample: " + point_id)
        admission_summary = dict(id=prep["id"], receipt=handoff["admission"])
    library_file = root/"sampled-library.json"
    if library_file.is_file():
        library = read(library_file)
        if admission_summary is None:
            raise ValueError("Sampled library lacks its library admission: " + point_id)
        built = read(checked(library["receipt"]))
        admission = admission_summary
        if (library.get("point") != point_id or library.get("variables") != measurement["variables"]
                or library["admission"] != admission["receipt"] or built["admission"] != admission["receipt"]
                or built["preparation"]["id"] != admission["id"] or built["pointId"] != point_id
                or built["preparation"]["status"] != "constructed" or built["variables"] != measurement["variables"]):
            raise ValueError("Physical comparison library differs from its admission: " + point_id)
        receipt_path = checked(library["receipt"])
        export_dir = receipt_path.parent
        published_at = Path(admission["receipt"]["path"]).resolve().parent
        sample_root = root.resolve()
        valid_publication = (published_at == sample_root or
                             (published_at.parent == sample_root and re.fullmatch(
                                 r"latch-publication(?:-attempt-(?:[2-9]|[1-9][0-9]+))?", published_at.name)))
        if not valid_publication or receipt_path.resolve() != published_at/"library/receipt.json":
            raise ValueError("Library receipt belongs to another export: " + point_id)
        masters, site, views = verify_export(export_dir)
        if (library["masters"] != masters or library["site"] != site
                or library["views"] != {name:ref(path) for name,path in views.items()}):
            raise ValueError("Sampled library differs from its exported views: " + point_id)
    return admission_summary, export_dir


def pending_detail_routes(rows):
    """Locate verified global routes with a finished official run under the same policy."""
    pending = []
    for row in rows:
        if row['status'] == 'verified':
            continue
        for policy, recovery in row.items():
            if not isinstance(recovery, dict) or 'plan' not in recovery:
                continue
            branches = recovery.get('branches', {})
            official = branches.get('official', {})
            research = branches.get('research', {})
            attempt = research.get('latestAttempt', {})
            if (official.get('verifiedThrough') == 'finish' and research.get('verifiedThrough') == 'global-route'
                    and attempt.get('stage') == 'detailed-route' and attempt.get('status') == 'timeout'):
                candidate = dict(pointId=row['pointId'], seed=row['seed'], policy=policy,
                                 plan=recovery['plan'], officialFinish=official['receipt'],
                                 researchGlobalRoute=research['receipt'], interruptedAttempt=attempt['receipt'])
                if 'nextPinAccess' in research:
                    candidate['nextPinAccess'] = research['nextPinAccess']
                pending.append(candidate)
    return sorted(pending, key=lambda item: item.get('nextPinAccess', {}).get('mode') != 'resume')


def collect_samples(design, roots, *, finalize_recoveries=False):
    """Rebuild published comparisons from native reports before including them in the DOE."""
    from m02_ibex_finish_evidence import collection_physical_checks
    with collection_physical_checks():
        return _collect_samples(design, roots, finalize_recoveries=finalize_recoveries)


def _collect_samples(design, roots, *, finalize_recoveries):
    from m02_7t_dff_catalog import read, ref
    from m02_ibex_finish_from_floorplan import checked
    from m02_compare_finished_coordinate import compare
    from m02_sampled_ibex_pairs import assigned_pairs, checked_shared_result, official_readback
    from statistics import median

    from functools import lru_cache
    from m02_campaign_workflow import index

    @lru_cache(maxsize=None)
    def publication_index(design_path, design_digest):
        rows = index(design_path,design_path.parent)
        if ref(design_path)['sha256'] != design_digest:
            raise ValueError('Campaign design changed while checking cell publications')
        return rows

    points = {point["pointId"]: point for point in design["points"]}
    sources = {}
    admissions = {}
    libraries = {}
    buffer_grids = {}
    outdated_floorplans = {}
    shared_index = None if isinstance(roots, (list, tuple)) and len(roots) == 1 else publication_index
    for root in roots:
        measurement = (read(root/"measurement.json") if (root/"measurement.json").is_file()
                       else routed_library_measurement(root, shared_index))
        point_id = measurement["point"]
        if point_id in sources or points.get(point_id, {}).get("variables") != measurement["variables"]:
            raise ValueError("Duplicate or incompatible measurement directory: " + point_id)
        source_plan = read(checked(measurement["design"]))
        original = [row for row in source_plan["points"] if row["pointId"] == point_id]
        if len(original) != 1 or original[0]["variables"] != measurement["variables"]:
            raise ValueError("Measurement source does not contain the selected point: " + point_id)
        if "bufferGrid" in measurement:
            buffer_grids[point_id] = measurement["bufferGrid"]
        sources[point_id] = root.resolve()
        admission, export_dir = sampled_library_export(root, measurement)
        if admission is not None:
            admissions[point_id] = admission
        if export_dir is not None:
            libraries[point_id] = ref((root/"sampled-library.json").resolve())
            from m02_placement_stream import required
            handoff_file = root/'sampled-ibex-floorplan.json'
            if handoff_file.is_file() and required(export_dir):
                handoff = read(handoff_file)
                inputs = read(checked(handoff['inputs']))
                placement = export_dir/'placement-stream/common.gds'
                if (not placement.is_file() or inputs['views']['commonGds'] != ref(placement)
                        or inputs['resolved']['GDS_FILES'] != [str(placement)]):
                    outdated_floorplans[point_id] = handoff['floorplan']
    rows = []
    deltas = {}
    # Each collection takes one assignment snapshot per library, including control donors.
    campaign_assignments = lru_cache(maxsize=None)(assigned_pairs)
    assignments_by_point = {}
    for assignment in design["pairs"]:
        point_id, seed = assignment["pointId"], assignment["seed"]
        row = dict(assignment, status="measurement-directory-not-supplied")
        rows.append(row)
        if point_id not in sources:
            continue
        root = sources[point_id]
        if point_id in buffer_grids:
            row["bufferGrid"] = buffer_grids[point_id]
        if point_id in admissions:
            row["libraryAdmission"] = admissions[point_id]
        if point_id not in libraries and (root/"sampled-library.json").is_file():
            # A publisher finished after the inventory pass. Read its library and
            # all downstream evidence together on the next collection.
            row["status"] = "awaiting-library-verification"
            continue
        directory = pair_directory(root)/f"seed-{seed}"
        research = directory/"research"
        result = directory/"paired-comparison.json"
        row["researchFinishPresent"] = (research/"physical-result.json").is_file()
        row["officialResultPresent"] = any(directory.glob("official-attempt-*/result.json"))
        receipts = list(directory.glob("official-attempt-*/official-readback.json"))
        shared = directory/'official-reuse.json'
        verified_reference = None
        shared_result = None
        if shared.is_file() and row['officialResultPresent']:
            raise ValueError('Ambiguous official control at '+str(directory))
        if (receipts and (not result.is_file() or point_id in outdated_floorplans)) or shared.is_file():
            if point_id not in assignments_by_point:
                handoff, _, assigned = campaign_assignments(root,official_only=True)
                if handoff["library"] != libraries.get(point_id) or handoff["point"] != point_id:
                    raise ValueError("Official attempt uses another sample library")
                assignments_by_point[point_id] = {sample["seed"]: (sample, pair) for sample, pair in assigned}
            sample, pair = assignments_by_point[point_id][seed]
            if sample["point"] != points[point_id] or read(checked(sample["design"])) != design:
                raise ValueError("Official attempt belongs to a different design")
            if shared.is_file():
                shared_result = checked_shared_result(directory, pair, assignment_reader=campaign_assignments)
                verified_reference = shared_result
                row['sharedOfficialReadback'] = ref(shared)
                row['officialResultPresent'] = True
            else:
                receipt, = receipts
                native = official_readback(receipt.parent/"result.json", pair)
                if read(receipt) != native:
                    raise ValueError("Official readback differs from native results")
                verified_reference = receipt.parent/"result.json"
                row["officialReadback"] = ref(receipt)
        if point_id in outdated_floorplans:
            row.update(status='awaiting-floorplan', supersededFloorplan=outdated_floorplans[point_id],
                       reason='Research floorplan requires the placement-coordinate stream',
                       researchFinishPresent=False)
            continue
        from m02_sampled_routing_recovery import recovery_path, recovery_readback
        policies = [(1,False,'met2','routingRecovery'),(4,False,'met2-4threads','routingRecovery4Threads'),
                                                  (4,True,'met2-4threads-full-capacity','routingRecoveryFullCapacity')]
        rebuild_baseline = (finalize_recoveries and not result.is_file() and row['researchFinishPresent']
                            and verified_reference is not None)
        running_recoveries = []
        paired_root = (directory/'sampled-row-placement').resolve()
        if (paired_root/'paired-comparison.json').exists() and not (paired_root/'paired-placement.json').is_file():
            raise ValueError('Published sampled pair lacks its placement manifest')
        if (paired_root/'paired-placement.json').is_file():
            from m02_replay_paired_detail_place import sampled_routing_progress
            from m02_campaign_workflow import paired_routing_owner
            handoff = read(root/'sampled-ibex-floorplan.json')
            if handoff['library'] != libraries.get(point_id) or handoff['point'] != point_id:
                raise ValueError('Paired placement refers to another sampled library')
            progress = sampled_routing_progress(directory,handoff,seed)
            row['pairedRowRouting'] = progress
            owner = paired_routing_owner(directory)
            if owner:
                progress['scheduler'] = owner
                running_recoveries.append('paired-row-placement')
            from m02_replay_paired_detail_place import finished_sampled_comparison
            finished = finished_sampled_comparison(root,handoff,seed,publish=finalize_recoveries)
            if finished:
                policy = 'paired-row-placement'
                delta = finished['researchMinusOfficial']
                progress.update(finished)
                deltas.setdefault((point_id,policy),[]).append(delta)
                if not result.is_file() and not rebuild_baseline:
                    row.update(status='verified',routingPolicy=policy,**finished)
            from m02_aligned_finish import collected_aligned_pair
            aligned = collected_aligned_pair(root,handoff,seed,paired_root)
            if aligned:
                policy = 'paired-track-alignment'
                row['pairedTrackAlignment'] = aligned
                deltas.setdefault((point_id,policy),[]).append(aligned['researchMinusOfficial'])
                if not result.is_file() and not rebuild_baseline and row['status'] != 'verified':
                    row.update(status='verified',routingPolicy=policy,**aligned)
        recovery_policies = [
                (threads,capacity,name+('-incremental-placement' if inc else ''),key+('Incremental' if inc else ''),inc)
                for threads,capacity,name,key in policies for inc in (False,True)]
        recovery_policies.append((4,True,'met2-4threads-full-capacity-incremental-placement-free-sites',
                                  'routingRecoveryFreeSites',True))
        recovery_policies.append((4,True,'met2-4threads-full-capacity-incremental-placement-free-sites-scoped',
                                  'routingRecoveryFreeSitesScoped',True))
        recovery_policies.append((4,True,'met2-4threads-full-capacity-incremental-placement-free-sites-new-buffers',
                                  'routingRecoveryNewBuffers',True))
        recovery_policies.append((4,True,'met2-4threads-full-capacity-incremental-placement-free-sites-new-buffers-powered',
                                  'routingRecoveryPoweredBuffers',True))
        original_policies = list(recovery_policies)
        recovery_policies += [(t,c,p+'-access2',f+'Access2',i) for t,c,p,f,i in original_policies]
        for threads,full_capacity,policy,field,incremental in recovery_policies:
            original_field = field.removesuffix('Access2')
            extra = {'free_sites':True} if original_field=='routingRecoveryFreeSites' else {}
            if original_field == "routingRecoveryFreeSitesScoped":
                extra = {"free_sites": "global-source"}
            if original_field == "routingRecoveryNewBuffers":
                extra = {"free_sites": "new-buffers"}
            if original_field == 'routingRecoveryPoweredBuffers':
                extra = {'free_sites':'powered-buffers'}
            if original_field != field:
                extra['min_access_points'] = 2
            recovery_dir = recovery_path(directory,threads,full_capacity,incremental,**extra)
            if not (recovery_dir/'prepared.json').is_file():
                if (recovery_dir/'paired-comparison.json').exists():
                    raise ValueError('Published recovery comparison has no prepared plan')
                continue
            recovery = recovery_readback(root,design,points[point_id],seed,libraries.get(point_id),
                                         threads=threads,full_capacity=full_capacity,incremental_placement=incremental,
                                         publish=finalize_recoveries,assignment_reader=campaign_assignments,**extra)
            row[field] = recovery
            from m02_regenerate_d_guides import published_view_comparisons
            diagnostics = published_view_comparisons(recovery_dir / 'prepared.json')
            if diagnostics:
                recovery['diagnosticViewComparisons'] = diagnostics
            if any(branch.get('latestAttempt',{}).get('status')=='running'
                   for branch in recovery.get('branches',{}).values()):
                running_recoveries.append(policy)
            if 'comparison' in recovery:
                delta = recovery['researchMinusOfficial']
                deltas.setdefault((point_id,policy),[]).append(delta)
                if not result.is_file() and not rebuild_baseline and row['status']!='verified':
                    row.update(status='verified', routingPolicy=policy, comparison=recovery['comparison'],
                               researchMinusOfficial=delta)
        if row['status']=='verified':
            continue
        if not result.is_file() and not rebuild_baseline:
            if not (root/"sampled-library.json").is_file():
                row["status"] = "library-admitted" if point_id in admissions else "awaiting-library"
            elif not (root/"sampled-ibex-floorplan.json").is_file():
                row["status"] = "awaiting-floorplan"
            elif not row["researchFinishPresent"]:
                floorplan = read(root/"sampled-ibex-floorplan.json")
                if floorplan["library"] != libraries.get(point_id):
                    raise ValueError("Research attempt uses another sample library")
                attempt = research_attempt(research, floorplan, read(checked(floorplan["library"])), points[point_id], seed)
                row["researchAttempt"] = attempt
                row["status"] = {"failed":"research-stage-failed", "running":"research-stage-running"}.get(
                    attempt["state"], "awaiting-research-finish")
            elif not row["officialResultPresent"]:
                row["status"] = "awaiting-official-finish"
            else:
                row["status"] = "awaiting-comparison"
            if running_recoveries:
                row.update(baselineStatus=row["status"],status="routing-recovery-running",
                           activeRoutingPolicies=running_recoveries)
            continue
        if point_id not in admissions:
            raise ValueError("Completed comparison lacks its library admission: " + point_id)
        report = compare(research, verified_reference) if rebuild_baseline else read(result)
        sample = read(checked(report["settings"]))["sample"]
        if (sample["point"] != points[point_id] or sample["seed"] != seed or
                read(checked(sample["design"])) != design or report["pointId"] != point_id):
            raise ValueError("Published comparison belongs to another experiment: " + str(result))
        handoff = read(root/"sampled-ibex-floorplan.json")
        if handoff["library"] != libraries.get(point_id):
            raise ValueError("Physical comparison does not use the sampled library: " + point_id)
        library = read(checked(handoff["library"]))
        treatment = checked(report["treatment"])
        official = checked(report["reference"])
        if (treatment != (research/"physical-result.json").resolve()
                or read(treatment)["floorplan"] != handoff["floorplan"]
                or library["receipt"] != read(treatment)["library"]
                or (official != shared_result if shared_result else
                    official.parent.parent != directory or not official.parent.match("official-attempt-*"))
                or (official != verified_reference if rebuild_baseline else report != compare(research, official))):
            raise ValueError("Published comparison differs from its physical runs: " + str(result))
        if rebuild_baseline:
            publish_baseline_comparison(result, report)
        row.update(status="verified", comparison=ref(result), researchMinusOfficial=report["researchMinusOfficial"])
        deltas.setdefault((point_id,"baseline"), []).append(report["researchMinusOfficial"])
    medians = {}
    by_policy = {}
    for (point_id,policy),values in deltas.items():
        if len(values)!=3:
            continue
        median_delta = {metric:median(row[metric] for row in values) for metric in values[0]}
        by_policy.setdefault(point_id,{})[policy] = median_delta
        if point_id not in medians or policy=='baseline':
            medians[point_id] = median_delta
    return dict(expectedPairs=len(rows), verifiedPairs=sum(row['status']=='verified' for row in rows),
                expectedPoints=len(points), measuredPoints=sorted(sources), admittedLibraryPoints=sorted(admissions),
                constructedLibraryPoints=sorted(libraries), completePoints=len(medians), threeSeedMedianDeltas=medians,
                threeSeedMediansByRoutingPolicy=by_policy, pendingDetailRoutes=pending_detail_routes(rows), pairs=rows)


def prepare_cells(design, options, cell):
    """Bind each design point to the same selected master and its advertised controls."""
    capabilities = options.get("capabilities") or []
    profile = next((entry for entry in capabilities if entry["cellName"] == cell), {})
    rows = []
    for point in design["points"]:
        v = point["variables"]
        height, arrangement = v["cell_height_tracks"], v["tx_arrangement"]
        count, phase = v["pin_access_count"], v["pin_offset_phase"]
        access = next((entry["values"] for entry in profile.get("accessCombinations", [])
                       if entry["height"] == height), [])
        reasons = []
        if not options.get("available"):
            reasons.append(options.get("reason") or "Experimental execution unavailable")
        if height not in profile.get("heights", []):
            reasons.append("Cell height unavailable")
        if arrangement not in (profile.get("arrangements") or ["fold"]):
            reasons.append("Transistor arrangement unavailable")
        if [count, phase] not in (access or [[1, 0]]):
            reasons.append("Joint pin access and phase unavailable")
        if options.get("continuousNfetVth0") is not True and v["vth0Scale"] not in options.get("nfetVth0Scales", []):
            reasons.append("Model scale unavailable")
        request = dict(cellName=cell, txArrangement=arrangement, cellHeightTracks=height,
                       pinAccessCount=count, pinOffsetPhase=phase, nfetVth0Scale=v["vth0Scale"])
        identity = {**request, "catalogSha256": options["catalogSha256"]} if "catalogSha256" in options else request
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        request["idempotencyKey"] = "m02_doe_" + hashlib.sha256(encoded).hexdigest()
        rows.append(dict(pointId=point["pointId"], reasons=reasons, request=request))
    return rows


def prepare_libraries(design, options, group_id, checked=None):
    if not options.get("available"):
        raise ValueError(options.get("reason") or "Research library unavailable")
    group = next((g for g in options["groups"] if g["id"] == group_id), None)
    if not group or not group.get("points"):
        raise ValueError("Library group has no advertised coordinate parameters")
    rows = []
    supported = set()
    if checked is not None and (checked.get("configurationId") != options["configurationId"]
            or checked.get("groupId") != group_id or len(checked["points"]) != len(design["points"])):
        raise ValueError("Library preflight differs from the requested design")
    for index, point in enumerate(design["points"]):
        variables = point["variables"]
        differences = {}
        for candidate in group["points"]:
            offered = candidate["variables"]
            if set(offered) != set(variables):
                raise ValueError("Library and design parameter names differ")
            differences[candidate["coordinate"]] = [k for k in variables if variables[k] != offered[k]]
        match = next((coord for coord, axes in differences.items() if not axes), None)
        request = {"groupId": group_id, "coordinate": match} if match else None
        row = {"pointId": point["pointId"], "variables": variables, "mismatchesByCoordinate": differences}
        if checked is not None:
            result = checked["points"][index]
            if (result["variables"] != variables or result["coordinate"] != match
                    or not isinstance(result["issues"], list) or result["ready"] is not (not result["issues"])):
                raise ValueError("Invalid library preflight result for " + point["pointId"])
            request = {"groupId": group_id, "variables": variables} if result["ready"] else None
            row["issues"] = result["issues"]
        if request:
            supported.add(point["pointId"])
        rows.append(dict(row, request=request))
    return {"configurationId": options["configurationId"], "groupId": group_id,
            "recipe": options["recipe"], "catalog": options["catalog"], "points": rows,
            "supportedPointCount": len(supported),
            "supportedPairCount": sum(pair["pointId"] in supported for pair in design["pairs"])}


def prepare_library_choices(design, options, groups, check):
    """Evaluate each caller-selected alternative under the same catalog revision."""
    if len(set(groups)) != len(groups):
        raise ValueError("Duplicate library group")
    if len(groups) > 1 and not options.get("supportsVariablePreflight"):
        raise ValueError("Comparing library groups requires exact variable preflight")
    results = []
    for group in groups:
        checked = check(group) if options.get("supportsVariablePreflight") else None
        results.append(prepare_libraries(design, options, group, checked))
    if len(results) == 1:
        return results[0]
    rows = []
    for alternatives in zip(*(result["points"] for result in results)):
        # Select one whole group. Equal coverage retains the specified priority.
        missing = [len({issue["master"] for issue in row["issues"]}) for row in alternatives]
        best = min(range(len(groups)), key=missing.__getitem__)
        rows.append(dict(alternatives[best], groupId=groups[best], missingMastersByGroup=dict(zip(groups, missing))))
    supported = {row["pointId"] for row in rows if row["request"]}
    return dict(configurationId=options["configurationId"], groupIds=groups, recipe=options["recipe"],
                catalog=options["catalog"], points=rows, supportedPointCount=len(supported),
                supportedPairCount=sum(pair["pointId"] in supported for pair in design["pairs"]))


def submit_ready_libraries(platform, design, preparation, journal):
    """Submit each ready library once per owner and configuration, retaining partial progress."""
    import fcntl
    groups = preparation.get("groupIds") or [preparation["groupId"]]
    binding = dict(platform=platform.rstrip("/"), configurationId=preparation["configurationId"],
                   groups=groups, points=design["points"], pairs=design["pairs"])
    journal.parent.mkdir(parents=True, exist_ok=True)
    with journal.with_name(journal.name+".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        record = json.loads(journal.read_text()) if journal.exists() else dict(binding=binding, preparations={})
        if record["binding"] != binding:
            raise ValueError("Existing batch belongs to a different design, group or platform configuration")
        ids = record["preparations"]
        rows = [row for row in preparation["points"] if row["request"]]
        if set(ids) - {row["pointId"] for row in rows}:
            raise ValueError("Previously admitted library no longer passes preflight")
        def persist():
            temp = journal.with_name(journal.name+".pending")
            temp.write_text(json.dumps(record, indent=2)+"\n")
            temp.replace(journal)
        persist()
        for row in rows:
            group = row.get("groupId", groups[0])
            request = dict(groupId=group, variables=row["variables"])
            receipt = platform_request(platform, "research-library-preparations", request, preparation["configurationId"])
            run = receipt.get("id")
            if (not isinstance(run,str) or not run or len(receipt.get("items",[])) != 8
                    or any(receipt.get(k) != v for k,v in request.items())):
                raise ValueError("Incorrect library preparation for "+row["pointId"])
            selected = dict(id=run, groupId=group, manifest=receipt["manifest"])
            key = row["pointId"]
            if (key in ids and ids[key] != selected) or any(k!=key and v["id"]==run for k,v in ids.items()):
                raise ValueError("Changed or duplicate library preparation for "+key)
            ids[key] = selected
            persist()
        return record


def submit_cells(rows, send):
    if any(row["reasons"] for row in rows):
        raise ValueError("The selected cell cannot implement the full design")
    for row in rows:
        workflow = send(row["request"])
        if not isinstance(workflow.get("id"), str) or not workflow["id"]:
            raise ValueError("Missing workflow receipt")
        row["workflow"] = workflow


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def platform_request(base, endpoint, payload=None, catalog_hash=None):
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError("Supply a platform origin")
    if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Use HTTPS for remote authenticated requests")
    headers = {"Cookie": os.environ["M02_SESSION_COOKIE"]}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        if endpoint != "research-library-preflight":
            headers["X-CSRF-Token"] = os.environ["M02_CSRF_TOKEN"]
        if catalog_hash:
            headers["If-Match"] = f'"{catalog_hash}"'
        data = json.dumps(payload, allow_nan=False).encode()
    request = urllib.request.Request(base.rstrip("/") + "/api/acg-cellgen/" + endpoint, data=data, headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=120) as response:
        return json.load(response)["data"]


def buffer_grid_directories(roots, marker):
    visited = set()
    parents = list(roots)
    while parents:
        parent = parents.pop()
        files = sorted((*parent.glob('*/'+marker), *parent.glob('*/platform-candidate/'+marker)))
        for path in files:
            candidate = path.parent
            if not (candidate/'plan.json').is_file() or not (candidate/'platform-refs.json').is_file():
                if (marker == 'latch-admission.json' and not any((candidate/name).exists()
                        for name in ('plan.json', 'platform-refs.json', 'selected-load-grid.json'))):
                    continue
                raise ValueError('Missing buffer grid plan or platform references: ' + str(candidate))
            if candidate.resolve() in visited or parent.resolve() not in candidate.resolve().parents:
                raise ValueError('Duplicate or misplaced buffer grid candidate')
            visited.add(candidate.resolve())
            yield parent, candidate
            if (candidate/'sampled-library.json').is_file():
                parents.append(candidate)


def attach_buffer_grid_results(design, roots, rows, *, finalize_recoveries=False):
    from m02_7t_dff_catalog import ref
    by_pair = {(row['pointId'], row['seed']): row for row in rows}
    for parent, candidate in buffer_grid_directories(roots, 'selected-load-grid.json'):
        if not (candidate/'sampled-library.json').is_file():
            continue
        expected = ref((parent/'sampled-library.json').resolve())
        variant = collect_samples(design, [candidate], finalize_recoveries=finalize_recoveries)
        for row in variant['pairs']:
            if 'bufferGrid' in row:
                if row['bufferGrid']['sourceLibrary'] != expected:
                    raise ValueError('Buffer grid source differs from its campaign parent')
                primary = by_pair[row['pointId'], row['seed']]
                primary.setdefault('bufferGridVariants', []).append(row)


def collect_campaign(design, directory, *, finalize_recoveries=False):
    roots = collected_campaign_roots(directory)
    results = collect_samples(design, roots, finalize_recoveries=finalize_recoveries)
    attach_buffer_grid_results(design, roots, results['pairs'], finalize_recoveries=finalize_recoveries)
    staged=prepared_campaign_points(directory,design)
    results['preparedDffInputs']=staged
    for row in results['pairs']:
        if row['pointId'] in staged and row['status']=='measurement-directory-not-supplied':
            row.update(status='dff-inputs-prepared',preparedDffInputs=staged[row['pointId']])
    design['results']=results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design-seed", required=True, type=int)
    parser.add_argument("--run-seeds", required=True, type=int, nargs=3)
    parser.add_argument("--platform", help="Authenticated origin for catalog preflight (M02_SESSION_COOKIE)")
    parser.add_argument("--cell", choices=["sky130_inverter", "sky130_fd_sc_hd__nand2_2"])
    parser.add_argument("--library-group", action="append", help="Check a complete library recipe. Repeat for alternative groups in priority order.")
    batch = parser.add_mutually_exclusive_group()
    batch.add_argument("--submit-ready-libraries", type=Path, metavar="JOURNAL", help="Submit all preflight-ready design points and checkpoint their preparation IDs")
    batch.add_argument("--submit-library-point", metavar="POINT_ID", help="Submit the exact five parameters of one design point after platform preflight")
    parser.add_argument("--expected-library-configuration", metavar="CONFIGURATION_ID",
                        help="Require the library configuration returned by an earlier preflight")
    parser.add_argument("--preflight-submitted-point-only", action="store_true",
                        help="Limit the library preflight to the point selected for submission")
    submit = parser.add_mutually_exclusive_group()
    submit.add_argument("--submit-supported-cells", action="store_true", help="Submit the supported subset and report the remaining points")
    submit.add_argument("--submit-cells", action="store_true", help="Submit the 48 distinct cell workflows; requires M02_CSRF_TOKEN")
    collection = parser.add_mutually_exclusive_group()
    collection.add_argument("--collect-campaign", type=Path, metavar="CAMPAIGN_DIR",
                            help="Discover all per-point measurement manifests and verify their library and Ibex results")
    collection.add_argument("--collect-sample", action="append", type=Path, metavar="MEASUREMENT_DIR",
                        help="Collect native-verified Ibex results; repeat for each measured point")
    parser.add_argument('--finalize-recoveries',action='store_true',
                        help='Publish missing pair reports for baseline and recovery runs with verified final results')
    args = parser.parse_args()
    collecting = args.collect_sample is not None or args.collect_campaign is not None
    if args.finalize_recoveries and not collecting:
        parser.error('--finalize-recoveries requires --collect-sample or --collect-campaign')
    if collecting and args.platform:
        parser.error("Collect results in a separate invocation from platform submission")
    if bool(args.platform) != bool(args.cell or args.library_group) or (args.submit_cells or args.submit_supported_cells) and not args.cell:
        parser.error("Supply --platform with --cell or --library-group. Cell submission requires --cell.")
    if (args.submit_library_point or args.submit_ready_libraries) and (not args.library_group or args.submit_cells or args.submit_supported_cells):
        parser.error("Library submission requires --library-group and cannot be combined with a cell submission")
    if args.expected_library_configuration is not None and not args.library_group:
        parser.error("--expected-library-configuration requires --library-group")
    if args.preflight_submitted_point_only and not args.submit_library_point:
        parser.error("--preflight-submitted-point-only requires --submit-library-point")
    try:
        design = create_design(args.design_seed, args.run_seeds)
        if collecting:
            if args.collect_campaign:
                collect_campaign(design,args.collect_campaign,finalize_recoveries=args.finalize_recoveries)
            else:
                design['results']=collect_samples(design,args.collect_sample,finalize_recoveries=args.finalize_recoveries)
        if args.library_group:
            scope = design
            if args.preflight_submitted_point_only:
                points = [p for p in design["points"] if p["pointId"] == args.submit_library_point]
                if len(points) != 1:
                    raise ValueError("Unknown design point")
                scope = dict(design, points=points)
            options = platform_request(args.platform, "research-library-options")
            if args.expected_library_configuration is not None and options["configurationId"] != args.expected_library_configuration:
                raise ValueError("Library configuration changed since the original preflight")
            def check(group):
                return platform_request(args.platform, "research-library-preflight", {
                    "groupId": group, "points": [p["variables"] for p in scope["points"]]
                }, options["configurationId"])
            preparation = prepare_library_choices(scope, options, args.library_group, check)
            design["libraryPreparation"] = preparation
            if args.submit_ready_libraries:
                if not options.get("supportsVariablePreflight"):
                    raise ValueError("Batch submission requires exact variable preflight")
                record = submit_ready_libraries(args.platform, design, preparation, args.submit_ready_libraries)
                design["submittedLibraries"] = record["preparations"]
            if args.submit_library_point:
                selected = next((p for p in preparation["points"] if p["pointId"] == args.submit_library_point), None)
                if selected is None:
                    raise ValueError("Unknown design point")
                payload = {"groupId": selected.get("groupId", args.library_group[0]), "variables": selected["variables"]}
                try:
                    receipt = platform_request(args.platform, "research-library-preparations", payload, options["configurationId"])
                except urllib.error.HTTPError as error:
                    if error.code != 422:
                        raise
                    failure = json.load(error).get("error", {})
                    details = failure.get("details") if isinstance(failure, dict) else None
                    if not details or details.get("variables") != selected["variables"]:
                        raise ValueError("Platform rejected the requested library point") from error
                    design["rejectedLibraryPoint"] = dict(pointId=selected["pointId"], **details)
                    print(json.dumps(design, indent=2))
                    parser.exit(2, "Library point rejected by catalog preflight\n")
                if not receipt.get("id") or any(receipt.get(k) != v for k,v in payload.items()):
                    raise ValueError("Library preparation receipt differs from the design point")
                design["submittedLibraryPoint"] = dict(pointId=selected["pointId"], preparation=receipt)
        if args.cell:
            options = platform_request(args.platform, "experimental-options")
            design["catalogSha256"] = options.get("catalogSha256")
            rows = prepare_cells(design, options, args.cell)
            design["cellWorkflows"] = rows
            design["supportedPointCount"] = sum(not row["reasons"] for row in rows)
            if args.submit_cells or args.submit_supported_cells:
                if args.submit_cells and design["supportedPointCount"] != len(rows):
                    print(json.dumps(design, indent=2))
                    parser.exit(2, "Cell submission blocked by catalog capabilities\n")
                submit_cells([row for row in rows if not row["reasons"]], lambda payload: platform_request(args.platform, "experimental-workflows", payload, design["catalogSha256"]))
    except urllib.error.HTTPError as exc:
        try:
            detail = json.load(exc)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            detail = exc.reason
        parser.error(f"Platform request failed (HTTP {exc.code}): {detail}")
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(design, indent=2, allow_nan=False))
