"""Read the frozen aligned ABAB routing experiments for a matching placement."""
import argparse
from collections import Counter
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_interdigit_nand_placement import ARCHIVE, verify_placement


def readback_seven(placement):
    verify_placement(7, placement)
    source = ref(placement/'receipt.json')
    inputs = read(placement/'receipt.json')
    config = read(placement/'config.json')
    config['placement_only'] = False
    archive = placement.parent/'h7-routing-controls.json'
    checked(dict(path=str(archive),sha256='a1010a636e9c95e8291c5660bcef5af3d3c977f0c5548438994840ade2ef3379'))
    outcomes = {}
    for case, item in read(archive).items():
        run = read(checked(item['execution']))
        report = read(checked(item['solver']))
        checked(run['log'])
        grid = placement/'interdigit.json' if 'placementReceipt' in run else checked(run['placement'])
        if 'placementReceipt' in run and run['placementReceipt'] != source:
            raise ValueError('Archived 7T routing placement differs')
        argv = run['command']
        for flag, path in [('--config', checked(run['config'])), ('--placement-input', grid),
                           ('--rules', checked(inputs['rules'])), ('--netlist', checked(inputs['netlist']))]:
            if argv[argv.index(flag)+1] != str(path):
                raise ValueError('Archived 7T routing argument differs: '+flag)
        if (argv[0]!=inputs['nativeTool']['path'] or read(run['config']['path'])!=config
                or run['timedOut'] or item['reason']!=report['reason_code']):
            raise ValueError('Archived 7T routing conditions or outcome differ')
        outcomes[case] = dict(report=item['solver'],execution=item['execution'],outcome=report['outcome'],
                              reason=report['reason_code'],feasibility=report['feasibility'])
    return dict(placement=source,archive=ref(archive),outcomes=outcomes,eligibleForFlow=False)


def readback(placement):
    verify_placement(9, placement)
    archive_receipt = ARCHIVE / 'route-30s-receipt.json'
    checked(dict(path=str(archive_receipt),
                 sha256='8baf29921417b34715a715d02f315d4416589f8f36fe817696fbe8d4848f7cdc'))
    receipt = read(archive_receipt)
    for group in ('boundInputsSha256', 'evidenceSha256'):
        for name, digest in receipt[group].items():
            checked(dict(path=str(ARCHIVE / name), sha256=digest))
    inputs = read(placement / 'receipt.json')
    for key, name in [('nativeTool', 'autocell'), ('rules', 'rules.json'),
                      ('netlist', 'input/sky130_fd_sc_hd__nand2_2.sp')]:
        if inputs[key]['sha256'] != receipt['boundInputsSha256'][name]:
            raise ValueError('Native routing input differs: ' + key)
    requested = read(placement / 'interdigit.json')
    archived = read(ARCHIVE / 'interleaved.json')
    for grid in (requested, archived):
        grid.pop('parent_placement_hash', None)
    if requested != archived:
        raise ValueError('Archived 9T routing placement differs')
    config = read(placement / 'config.json')
    config.update(placement_only=False, routing_stage_base_timeout_ms=30000)
    if config != read(ARCHIVE / 'route-config-30s.json'):
        raise ValueError('Archived routing configuration differs')
    outcomes = {}
    for case in ('interleaved', 'grouped'):
        name = requested['cell_name'] + '_placement_replay'
        path = ARCHIVE / ('route-30s-' + case) / 'route' / (name + '.routing.json')
        report = read(path)
        outcomes[case] = dict(report=ref(path), outcome=report['outcome'],
                              reason=report['reason_code'], feasibility=report['feasibility'])
        from m02_interdigit_nand_route import routed_stream
        stream = routed_stream(path,report,name)
        if stream:
            outcomes[case]['routedGds'] = stream
    return dict(placement=ref(placement / 'receipt.json'), archive=ref(archive_receipt),
                outcomes=outcomes, eligibleForFlow=False)


def verified_routed_stream(directory, run, master):
    from m02_interdigit_nand_route import routed_stream
    if run['status'] != 'native-route-reported' or run['timedOut'] or run['returnCode'] != 0:
        raise ValueError('Routed stream requires a completed native routing run')
    report = checked(run['nativeRoute'])
    if report != directory/'native/route'/(master+'.routing.json'):
        raise ValueError('Native routing report belongs to another execution')
    stored = run['routedGds']
    if checked(stored['stream']) != report.parent/(master+'.gds') or stored['master'] != master:
        raise ValueError('Stored stream belongs to another master or execution')
    current = routed_stream(report, read(report), master)
    if not current or current['stream'] != stored['stream']:
        raise ValueError('Stored stream differs from native routing result')
    return current


def offset_readbacks(placement, height):
    from m02_interdigit_nand_route import STEPPED_ROUTER, shift_rows
    source = read(placement/'receipt.json')
    base = placement.parent
    results = []
    for path in sorted([*base.glob(f'h{height}-stepped-route-*/execution.json'),
                        *base.glob(f'h{height}-offset-screen-v1/*/execution.json')]):
        run = read(path)
        if run['placementReceipt'] != ref(placement/'receipt.json'):
            raise ValueError('Offset trial uses another placement')
        tool, config, rules, netlist, grid = [checked(binding) for binding in run['inputs']]
        if (rules!=checked(source['rules']) or netlist!=checked(source['netlist'])
                or config!=path.parent/'config.json' or grid!=path.parent/'grid.json'
                or run['inputs'][0]!=STEPPED_ROUTER):
            raise ValueError('Offset trial uses different routing inputs')
        expected = read(placement/'interdigit.json')
        actual = read(grid)
        width_change = actual['grid']['cell_width']-expected['grid']['cell_width']
        offset = run.get('rowOffsetColumns',width_change)
        sharing = run.get('shareSeriesDiffusion', False)
        alternate = run.get('alternatingPmosFingers',False)
        padded = run.get('paddedEdges',False)
        gaps = run.get('internalGaps',False)
        spread = run.get('outerNmosPairs',False)
        columns = run.get('gapColumns',[])
        shift_rows(expected,offset,sharing,alternate,padded,gaps,spread,columns)
        if actual!=expected or (not sharing and abs(offset)+2*int(padded)!=width_change):
            raise ValueError('Offset trial changed the source transistor placement')
        expected_command = [str(tool),'--config',str(config),'--rules',str(rules),'--netlist',str(netlist),
                            '--placement-input',str(grid),'--output',str(path.parent/'native')]
        settings = read(config)
        original = dict(read(placement/'config.json'),placement_only=False,experimental_sky130_local_fixed_plan=not run.get('standardFixedPlan',False))
        if 'routing_stage_base_timeout_ms' in settings:
            original['routing_stage_base_timeout_ms'] = settings['routing_stage_base_timeout_ms']
        staged = run.get('stagedRouting',False)
        if staged:
            original['routing_stage_enable'] = True
            for stage in ('relaxed','negotiation'):
                key = f'routing_stage_{stage}_timeout_ms'
                if key in settings:
                    original[key] = settings['routing_stage_base_timeout_ms']
        if run['command']!=expected_command or settings!=original or settings['track_num']!=height:
            raise ValueError('Offset trial used different routing conditions')
        log = checked(run['log'])
        if log != path.parent/'run.log':
            raise ValueError('Offset trial log belongs to another execution')
        lines = log.read_text(errors='replace').splitlines()
        failures = [line for line in lines if line.startswith('SKY130_LOCAL_FIXED_REJECT ')]
        status = run['status']
        if failures and not run['timedOut'] and run['returnCode'] and 'Error: placement replay failed: source-bound local fixed geometry rejected' in lines:
            status = 'fixed-geometry-rejected'
        elif status=='fixed-geometry-rejected':
            raise ValueError('Missing native fixed-geometry rejection')
        candidates = [int(line.split()[-1]) for line in lines if line.startswith('SKY130_EXPERIMENTAL_CONTACT_CANDIDATES ')]
        trial = dict(gapColumns=columns,outerNmosPairs=spread,stagedRouting=staged,internalGaps=gaps,paddedEdges=padded,standardFixedPlan=run.get('standardFixedPlan',False),shareSeriesDiffusion=sharing,alternatingPmosFingers=alternate,offset=offset,execution=ref(path),status=status,geometryFailures=len(failures),
                     contactCandidates=candidates,timeoutSeconds=run['timeoutSeconds'],
                     solverTimeoutMs=settings.get('routing_stage_base_timeout_ms'))
        if staged:
            trial['solverStages'] = []
            for line in lines:
                match = re.fullmatch(r'Routing stage (\w+) \[([^\]]+)\]: route_accept=(\d+) phase=(\d+) restart=(\d+) seed=(\d+) -> (sat|unsat|unknown) \((\d+)ms\)',line)
                if match:
                    stage, profile, accept, phase, restart, seed, outcome, elapsed = match.groups()
                    trial['solverStages'].append(dict(stage=stage,profile=profile,routeAccept=int(accept),
                        phase=int(phase),restart=int(restart),seed=int(seed),outcome=outcome,elapsedMs=int(elapsed)))
        if not staged and not gaps and height == 9 and offset == 0 and sharing and alternate and run.get('standardFixedPlan'):
            relative, digest = (
                ('first-stage-pj20uzyz/one-bit.json','57e9bdbc5ee08e6232762afe7dd3d32186c57796f363f26372b146fc9d5dfc49')
                if padded else ('constraint-replay-sYr8wX4R/one-bit.json','4f2378bc3e631ff9063c8f1f1ce6d9c3afe2e6b60555a7d45142cf33c3a0ba1a'))
            if spread and not padded:
                relative = 'first-stage-tyma6rsw/integer-replay/full-propagation.json'
                digest = '4e26018452cfce437a60b75ecc6fb904da8890b086df913ab6d9ce85bf858a72'
            proof = path.parent/relative
            if proof.is_file():
                binding = dict(path=str(proof),sha256=digest)
                replay = read(checked(binding))
                capture = read(checked(replay['capture']))
                if (capture['source'] != trial['execution'] or capture['inputs'] != run['inputs']
                        or replay['checks']['all']['status'] != 'unsat'):
                    raise ValueError('First-stage proof differs from the archived execution')
                for item in (replay['script'],capture['formula'],capture['exporter'],capture['z3']):
                    checked(item)
                trial['firstStageFeasibility'] = dict(status='unsat',proof=binding)
        match = path.parent/'first-stage-nt7agdla/exact-formula-readback.json'
        if not staged and gaps and match.is_file():
            witness = read(checked(dict(path=str(match),sha256='ef812e555893aba1f0d9bf28b9972fdab421b20bbf433485e6b13471609fc796')))
            capture = read(checked(witness['capture']))
            replay = read(checked(witness['replay']))
            original = read(checked(replay['capture']))
            if (capture['source'] != trial['execution'] or capture['inputs'] != run['inputs']
                    or capture['formula']['sha256'] != original['formula']['sha256']
                    or witness['status'] != 'unsat' or replay['checks']['all']['status'] != 'unsat'):
                raise ValueError('First-stage replay differs from the selected internal-gap placement')
            for item in (capture['formula'],original['formula'],capture['exporter'],original['z3'],replay['script']):
                checked(item)
            trial['firstStageFeasibility'] = dict(status='unsat',proof=ref(match))
        if 'routedGds' in run:
            trial['routedGds'] = verified_routed_stream(path.parent,run,actual['cell_name']+'_placement_replay')
        results.append(trial)
    return sorted(results,key=lambda row:row['offset'])


def archived_solver_rejection(placement, matches, solver_timeout_ms):
    proof = placement.parent/'h7-stage-formulas-1/stage-readback.json'
    if not proof.is_file():
        return None
    archive = read(checked(dict(path=str(proof),sha256='78500021b3c43d68502317764590d54f49253af4907dee4c3311f534ecc73368')))
    capture = read(checked(archive['capture']))
    for trial in matches:
        execution = read(checked(trial['execution']))
        if trial['solverTimeoutMs'] != solver_timeout_ms or execution['inputs'] != capture['inputs']:
            continue
        normal = archive['normal']
        replay = read(checked(normal['replay']))
        checked(normal['formula'])
        if (capture['formulas'][0] != normal['formula'] or not normal['acceptedForRouting']
                or replay['nativeFormula']['sha256'] != normal['formula']['sha256']
                or replay['checks']['original']['status'] != 'unsat'):
            raise ValueError('Normal native routing formula lacks an unforced infeasibility proof')
        return dict(status='solver-proved-infeasible',execution=trial['execution'],proof=ref(proof))
    return None


def previous_route_result(placement, height, offset, solver_timeout_ms, share_series=False, alternate_pmos=False, standard_fixed_plan=False, pad_edges=False, internal_gaps=False, staged=False, spread_pairs=False, gap_columns=()):
    if not (placement/'receipt.json').is_file():
        return None
    verify_placement(height, placement)
    if offset is None:
        from m02_interdigit_nand_route import shift_rows
        _, offset = shift_rows(read(placement/'interdigit.json'), None, share_series)
    if solver_timeout_ms is None:
        solver_timeout_ms = read(placement/'config.json').get('routing_stage_base_timeout_ms')
    requested_gaps = [2,6] if internal_gaps else sorted(gap_columns)
    matches = [trial for trial in offset_readbacks(placement, height) if trial['offset'] == offset
               and trial.get('shareSeriesDiffusion', False) == share_series
               and trial.get('alternatingPmosFingers', False) == alternate_pmos
               and trial.get('standardFixedPlan',False) == standard_fixed_plan
               and trial.get('paddedEdges',False) == pad_edges
               and ([2,6] if trial.get('internalGaps') else trial.get('gapColumns',[])) == requested_gaps
               and trial.get('outerNmosPairs',False) == spread_pairs
               and trial.get('stagedRouting',False) == staged]
    for trial in matches:
        if 'routedGds' in trial and trial['solverTimeoutMs'] == solver_timeout_ms:
            return trial
    if staged and height == 9 and type(solver_timeout_ms) is int and 0 < solver_timeout_ms <= 2147483647:
        archive = placement.parent/'h9-stepped-route-12/stage-comparison-q8vqwkcy/comparison.json'
        if archive.is_file():
            binding = dict(path=str(archive),sha256='2dbf3a48d793068c4076396989a901623e74885733307307f287566ec355cf82')
            comparison = read(checked(binding))
            for trial in matches:
                if trial['execution'] != comparison['execution']:
                    continue
                if comparison['inputs'] != read(checked(trial['execution']))['inputs']:
                    raise ValueError('Captured stages differ from the selected execution')
                proof_path = placement.parent/'h9-stepped-route-9/constraint-replay-sYr8wX4R/one-bit.json'
                proof = dict(path=str(proof_path),sha256='4f2378bc3e631ff9063c8f1f1ce6d9c3afe2e6b60555a7d45142cf33c3a0ba1a')
                replay = read(checked(proof))
                capture = read(checked(replay['capture']))
                if replay['checks']['all']['status'] != 'unsat':
                    raise ValueError('Expected a verified full-formula rejection')
                reference = checked(capture['formula']).read_bytes().split(b'\n',1)
                if not re.fullmatch(rb'\(set-option :opt.timeout [0-9]+\)',reference[0]):
                    raise ValueError('Unexpected reference solver option')
                for name in ('base','relaxed','negotiation'):
                    formula = checked(comparison['stages'][name]['formula']).read_bytes().split(b'\n',1)
                    if (formula[0] != f"(set-option :opt.timeout {trial['solverTimeoutMs']})".encode()
                            or formula[1:] != reference[1:]):
                        raise ValueError('Staged routing formula differs from the verified rejection')
                return dict(status='solver-proved-infeasible',execution=trial['execution'],
                            comparison=binding,proof=proof,
                            capturedSolverTimeoutMs=trial['solverTimeoutMs'],requestedSolverTimeoutMs=solver_timeout_ms)
    geometry = next((trial for trial in matches if trial['status'] == 'fixed-geometry-rejected'), None)
    if not staged and not geometry and height == 7 and share_series and offset == 6 and alternate_pmos:
        proof = placement.parent/'h7-stepped-route-7/formula-replay/result.json'
        if proof.is_file():
            binding = dict(path=str(proof),sha256='5b5778e71155ac665f517ceb2e24e170d014d73b3367b48fd1bf83b24fe483d5')
            replay = read(checked(binding))
            for trial in matches:
                if trial['execution'] != replay['source'] or trial['solverTimeoutMs'] != solver_timeout_ms:
                    continue
                run = read(checked(trial['execution']))
                if replay['inputs'] != run['inputs'] or replay['status'] != 'unsat':
                    raise ValueError('Alternating finger proof differs from the selected native inputs')
                for key in ('normalFormula','exporter','z3'):
                    checked(replay[key])
                return dict(status='solver-proved-infeasible',execution=trial['execution'],proof=binding)
    if not staged and not geometry and height == 7 and share_series and offset == 6 and not alternate_pmos:
        return archived_solver_rejection(placement, matches, solver_timeout_ms)
    return geometry


def shared_first_stage_conflict(placement, formula):
    """Recognize an archived unsatisfiable subset in a fresh native query."""
    archive = placement.parent/'h9-stepped-route-9/constraint-replay-sYr8wX4R/left-prefix.json'
    if not archive.exists():
        return None
    binding = dict(path=str(archive), sha256='4fd09dce59920d33ac9c06a0e7400f7b2c05ee792128077f80e271dfaa56fe52')
    record = read(checked(binding))
    subset = record['checks']['slice-0-5']
    checked(record['script'])
    capture = read(checked(record['capture']))
    checked(capture['z3'])

    def commands(path):
        # Both files are direct exports of the pinned native solver.
        return [item.strip() for item in re.split(r'(?=^\((?:assert|declare-fun|set-option|check-sat)\b)', path.read_text(), flags=re.M) if item.strip()]

    reference = commands(checked(capture['formula']))
    current = commands(formula)
    def context(items):
        return [item for item in items if not item.startswith(('(assert ', '(declare-fun '))
                and not re.fullmatch(r'\(set-option :opt.timeout [0-9]+\)', item)]
    if context(reference) != context(current):
        return None
    assertions = [item for item in reference if item.startswith('(assert ')]
    indices = subset['originalAssertionIndexes']
    if subset['status'] != 'unsat' or len(set(indices)) != subset['assertions']:
        raise ValueError('Invalid archived local routing proof')
    required = Counter(assertions[i] for i in indices)
    used = set(re.findall(r'\|[^|]+\|',' '.join(required)))
    declarations = {f'(declare-fun {name} () Int)' for name in used}
    if not declarations.issubset(reference) or not declarations.issubset(current):
        return None
    if required - Counter(item for item in current if item.startswith('(assert ')):
        return None
    return dict(status='unsat', scope='first-stage', archive=binding,
                subset='slice-0-5', matchedAssertions=len(indices))


def capture_first_stage(placement, height, execution, capture_timeout=30):
    """Export the first native feasibility query for one verified timeout."""
    verify_placement(height, placement)
    selected = ref(execution)
    trial = next((row for row in offset_readbacks(placement,height) if row['execution'] == selected),None)
    if not trial or trial['status'] != 'process-time-limit':
        raise ValueError('Expected a verified, time-limited routing attempt for this placement')
    return capture_native_query(execution,placement.parent,capture_timeout,
                                conflict_placement=placement if height==9 else None)


def capture_native_query(execution, archive, capture_timeout, *, conflict_placement=None):
    selected = ref(execution)
    run = read(checked(selected))
    if run['status']!='process-time-limit':
        raise ValueError('Expected time-limited native route')
    exporter = checked(dict(path=str(archive/'h7-expanded-gate-proof-1/export.so'),
                            sha256='cdcf3d17ee40e2ec0f1ae4eacbb7a6b454ecce4a9d94cae08c3c5d0027683ec5'))
    output = Path(tempfile.mkdtemp(dir=execution.parent,prefix='first-stage-'))
    formula = output/'normal.smt2'
    command = [*run['command'][:-1],str(output/'native')]
    log = output/'capture.log'
    with log.open('w') as stream:
        result = subprocess.run(command, cwd=output,stdout=stream,stderr=subprocess.STDOUT,timeout=capture_timeout,
                                env=dict(os.environ,LD_PRELOAD=str(exporter),M02_FORMULATION=str(formula)))
    if result.returncode != 20 or not formula.is_file():
        raise ValueError('Native exporter did not capture its first assumption-free query. See '+str(log))
    text = formula.read_text().strip()
    if not text.endswith('(check-sat)') or text.count('(check-sat)') != 1 or '(assert ' not in text:
        raise ValueError('Incomplete native feasibility query')
    for item in [selected,*run['inputs']]:
        checked(item)
    receipt = output/'capture.json'
    result = dict(source=selected,inputs=run['inputs'],exporter=ref(exporter),formula=ref(formula),
                  command=command,log=ref(log))
    conflict = shared_first_stage_conflict(conflict_placement,formula) if conflict_placement else None
    if conflict:
        result['sharedConflict'] = conflict
    save(receipt,result)
    return ref(receipt)


def compare_staged_formulas(placement, height, execution):
    """Compare native hard constraints along the unknown-result fallback path."""
    selected = ref(execution)
    trial, = [row for row in offset_readbacks(placement,height) if row['execution'] == selected]
    expected = ['base','relaxed','negotiation']
    attempts = trial.get('solverStages', [])
    if ([item['stage'] for item in attempts] != expected or any(item['outcome'] != 'unknown' for item in attempts)):
        raise ValueError('Expected three recorded unknown native solver stages')
    run = read(checked(selected))
    driver = checked(dict(path=str(placement.parent/'h7-stage-formulas-1/capture.so'),
                          sha256='403cb82ebd223ec193bd922da8dd018c2bec6e1be155898c79a83d37d5eb4909'))
    output = Path(tempfile.mkdtemp(dir=execution.parent,prefix='stage-comparison-'))
    log = output/'capture.log'
    command = [*run['command'][:-1],str(output/'native')]
    with log.open('w') as stream:
        result = subprocess.run(command, cwd=output, stdout=stream, stderr=subprocess.STDOUT, timeout=180,
                                env=dict(os.environ,LD_PRELOAD=str(driver),M02_CAPTURE=str(output)))
    stages = re.findall(r'^Routing stage (\w+) \[[^\]]+\]:.* -> unknown \(',log.read_text(),re.M)
    if stages != expected:
        raise ValueError('Diagnostic fallback path differs from recorded native stages')
    summaries = {}
    previous = None
    for index, stage in enumerate(stages,1):
        path = output/f'call-{index}.smt2'
        contents = path.read_text()
        if not contents.strip().endswith('(check-sat)'):
            raise ValueError('Incomplete captured solver input')
        commands = re.split(r'(?=^\()',contents,flags=re.M)
        assertions = Counter(hashlib.sha256(cmd.strip().encode()).hexdigest()
                             for cmd in commands if cmd.startswith('(assert '))
        if not assertions or sum(assertions.values()) != contents.count('(assert '):
            raise ValueError('Incomplete native hard constraints')
        declarations = sorted(cmd.strip() for cmd in commands if cmd.startswith('(declare-fun '))
        summary = dict(formula=ref(path),assertions=sum(assertions.values()),declarations=len(declarations),
                       declarationDigest=hashlib.sha256('\n'.join(declarations).encode()).hexdigest())
        if previous is not None:
            summary.update(removedFromPrevious=sum((previous-assertions).values()),
                           addedToPrevious=sum((assertions-previous).values()))
        summaries[stage] = summary
        previous = assertions
    for item in [selected,*run['inputs']]:
        checked(item)
    capture = output/'comparison.json'
    save(capture,dict(execution=selected,inputs=run['inputs'],driver=ref(driver),log=ref(log),
                      captureExit=result.returncode,stages=summaries,
                      diagnosticQueries=[ref(path) for path in sorted(output.glob('call-*.smt2'))
                                         if int(path.stem.split('-')[1])>len(stages)]))
    return ref(capture)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('placement', type=Path)
    parser.add_argument('--height', type=int, choices=(7,9), default=9)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--compare-staged-formulas',type=Path,metavar='EXECUTION_JSON',
                       help='Compare the hard constraints from the three recorded native fallback stages')
    modes.add_argument('--solve-first-stage',type=Path,metavar='EXECUTION_JSON',
                       help='Capture a verified native timeout and solve its first feasibility query as Boolean constraints')
    modes.add_argument('--capture-first-stage',type=Path,metavar='EXECUTION_JSON',
                        help='Export the first solver query of a verified timeout in a fresh directory')
    args = parser.parse_args()
    reader = readback_seven if args.height == 7 else readback
    placement = args.placement.resolve()
    if args.compare_staged_formulas:
        print(json.dumps(compare_staged_formulas(placement,args.height,args.compare_staged_formulas.resolve())))
        raise SystemExit(0)
    if args.solve_first_stage:
        from m02_interdigit_boolean_replay import replay
        capture = checked(capture_first_stage(placement,args.height,args.solve_first_stage.resolve(),capture_timeout=120))
        replay(capture,capture.parent/'boolean-replay.json',55000)
        raise SystemExit(0)
    if args.capture_first_stage:
        print(json.dumps(capture_first_stage(placement,args.height,args.capture_first_stage.resolve())))
        raise SystemExit(0)
    result = reader(placement)
    result['offsetTrials'] = offset_readbacks(placement,args.height)
    print(json.dumps(result, indent=2))
