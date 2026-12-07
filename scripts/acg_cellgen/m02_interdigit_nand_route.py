"""Continue from a verified M02 interdigit NAND2 placement with the stepped-well router."""
import argparse
import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path
import subprocess
import shutil


from arrangement_replay_probe import grid_hash
from m02_interdigit_nand_placement import ARCHIVE, verify_placement
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from scan_ibex_inputs import gds_cells
from run_source_derivative import DEFAULT_ROOT, DEFAULT_RUNROOT


STEPPED_ROUTER = dict(path=str(ARCHIVE/'build-current-v1/bin/autocell'),
                      sha256='cac0ec93eaa7524e11e9554be4bb3308b0a6979fc6bf29cd9715788ee0fb3cb4')


def routed_stream(report, native, master):
    if native['outcome'] != 'ROUTED':
        return None
    if native['feasibility'] != 'FEASIBLE' or native['status'] != 'ROUTED':
        raise ValueError('Contradictory native routing status')
    gds = report.parent/(master+'.gds')
    if not gds.is_file() or not gds.stat().st_size:
        raise ValueError('Native routing reported success without a GDS')
    reader = shutil.which('klayout')
    if not reader:
        raise ValueError('KLayout is required to read the routed GDS')
    binding = ref(gds)
    if master not in gds_cells(reader,[gds]) or ref(gds)!=binding:
        raise ValueError('Routed GDS lacks the expected nonempty master or changed during readback')
    return dict(stream=binding,master=master,reader=ref(Path(reader).resolve()))


def collect_native_stream(report, native, master):
    gds = report.parent / (master + '.gds')
    ascii_file = gds.with_suffix('.ascii')
    if gds.exists() or not ascii_file.is_file() or native['outcome'] != 'ROUTED':
        return routed_stream(report, native, master)
    if native['status'] != 'ROUTED' or native['feasibility'] != 'FEASIBLE':
        raise ValueError('Contradictory native routing status')
    closure = ARCHIVE / 'execution-closure'
    converter = checked(dict(path=str(closure / 'scripts/ascii_to_gds_gdstk.py'),
                             sha256='49dee91c1f220e29538e6185d5670c3b95535076703ffc1eb74468394997251d'))
    image = 'sha256:34f5b06aeb0073985b15fe79649d218c1ebfaf003055c7ce7d82616138be9fe9'
    source = ref(ascii_file)
    with TemporaryDirectory(dir=report.parent) as tmp:
        staged = Path(tmp) / gds.name
        command = ['podman', '--root', DEFAULT_ROOT, '--runroot', DEFAULT_RUNROOT,
                   'run', '--rm', '--pull=never', '--network=none', '--read-only',
                   '--userns=keep-id', '--user', f'{os.getuid()}:{os.getgid()}', '-v', f'{converter}:/converter.py:ro',
                   '-v', f'{ascii_file.resolve()}:/input.ascii:ro', '-v', f'{staged.parent.resolve()}:/output:rw',
                   '--entrypoint', 'python3', image, '/converter.py', '--ascii', '/input.ascii',
                   '--gds', '/output/' + gds.name]
        subprocess.run(command, check=True, timeout=45,
                       env=dict(os.environ, XDG_RUNTIME_DIR=str(Path(DEFAULT_RUNROOT).parent)))
        verified = routed_stream(staged.parent / report.name, native, master)
        if ref(ascii_file) != source:
            raise ValueError('Native ASCII changed during conversion')
        staged.replace(gds)
        verified.update(stream=ref(gds), conversion=dict(source=source, converter=ref(converter), image=image))
        return verified


def shift_rows(grid, row_offset_columns, share_series=False, alternate_pmos=False, pad_edges=False, internal_gaps=False, spread_pairs=False, gap_columns=()):
    row = grid['grid']['rows'][0]
    source_width = row['width']
    dummy = next(f for f in row['nmos'] if f['name'] == 'dummy')
    if spread_pairs and (row_offset_columns != 0 or not share_series or not alternate_pmos or internal_gaps):
        raise ValueError('Outer NMOS pairs require aligned alternating gates without inserted internal gaps')
    if gap_columns and (internal_gaps or row_offset_columns != 0 or not share_series or not alternate_pmos):
        raise ValueError('Explicit gaps require aligned shared-series and alternating rows')
    gaps = (2,6) if internal_gaps else tuple(gap_columns)
    if any(type(col) is not int or not 1 <= col <= 7 for col in gaps) or len(set(gaps)) != len(gaps):
        raise ValueError('Gap columns must be distinct integers from 1 to 7')
    if alternate_pmos:
        # Each of the four parallel PMOS devices has two physical fingers.
        # Preserve every finger and the original shared diffusion at every slot.
        slots = [i for i,finger in enumerate(row['pmos']) if finger['name'] != 'dummy']
        fingers = [row['pmos'][i] for i in slots]
        if [f['gate'] for f in fingers] != ['A','A','B','B']*2:
            raise ValueError('Expected paired PMOS fingers of the interdigit NAND2')
        for pos, source in enumerate((0,2,1,3,4,6,5,7)):
            finger = dict(fingers[source])
            original = fingers[pos]
            if finger['left'] != original['left']:
                finger['left'],finger['right'] = finger['right'],finger['left']
            if any(finger[k] != original[k] for k in ('left','right','width','vt','nfin')):
                raise ValueError('Alternating fingers would change the PMOS diffusion')
            row['pmos'][slots[pos]] = finger
    if share_series:
        devices = [dict(f) for f in row['nmos'] if f['name'] != 'dummy']
        if [f['gate'] for f in devices] != ['A', 'B', 'A', 'B']:
            raise ValueError('Series diffusion sharing requires the ABAB NAND2')
        for device in (devices[1], devices[2]):
            device['left'], device['right'] = device['right'], device['left']
        for first, second in (devices[:2], devices[2:]):
            if first['right'] != second['left'] or first['width'] != second['width']:
                raise ValueError('Adjacent NAND2 devices cannot share this diffusion')
        # With aligned rows the second AB pair starts on the next A gate.
        gap = 2 if row_offset_columns == 0 and alternate_pmos else 1
        if spread_pairs:
            gap = 4
        row['nmos'] = [*devices[:2], *([dummy] * gap), *devices[2:]]
    offset = row_offset_columns
    if offset is None:
        offset = len(row['nmos']) + 1 if share_series else source_width
    if offset == 0:
        if not (share_series and alternate_pmos):
            raise ValueError('Aligned rows require shared series diffusion and alternating PMOS fingers')
        for column, finger in enumerate(row['nmos']):
            if finger['name'] != 'dummy' and row['pmos'][column]['gate'] != finger['gate']:
                raise ValueError('Aligned NAND2 rows disagree on a shared gate column')
    shifted = 'pmos' if offset > 0 else 'nmos'
    row[shifted] = [dummy] * abs(offset) + row[shifted]
    width = max(len(row['nmos']), len(row['pmos']))
    for side in ('pmos', 'nmos'):
        row[side] = row[side] + [dummy] * (width - len(row[side]))
        if gaps:
            if offset != 0 or width != 8:
                raise ValueError('Internal gaps require the eight-column aligned NAND2')
            fingers = row[side]
            row[side] = []
            for col,finger in enumerate(fingers,1):
                row[side].append(finger)
                if col in gaps:
                    row[side].append(dummy)
        if pad_edges:
            row[side] = [dummy, *row[side], dummy]
    row['width'] = grid['grid']['cell_width'] = len(row['nmos'])
    grid['cell_width_cpp'] = row['width'] + 2
    grid['parent_placement_hash'] = grid['placement_hash']
    grid['placement_hash'] = grid_hash(grid['grid'])
    return source_width, offset


def route(placement, output, timeout, solver_timeout_ms=None, *, height=7, row_offset_columns=None, share_series=False, alternate_pmos=False, standard_fixed_plan=False, pad_edges=False, internal_gaps=False, staged=False, spread_pairs=False, gap_columns=()):
    receipt_path = placement/'receipt.json'
    receipt = read(receipt_path)
    verify_placement(height, placement)
    grid = read(placement/'interdigit.json')
    config = read(placement/'config.json')
    if config['track_num'] != height or config['placement_only'] is not True or config['tech'] != 'sky130':
        raise ValueError('Unexpected placement configuration')
    rules, netlist = [checked(receipt[key]) for key in ('rules', 'netlist')]
    tool = checked(STEPPED_ROUTER)
    config.update(placement_only=False, experimental_sky130_local_fixed_plan=not standard_fixed_plan)
    if solver_timeout_ms is not None:
        if solver_timeout_ms < 1:
            raise ValueError('Solver timeout must be positive')
        config['routing_stage_base_timeout_ms'] = solver_timeout_ms
    if staged:
        config['routing_stage_enable'] = True
        if solver_timeout_ms is not None:
            for stage in ('relaxed','negotiation'):
                config[f'routing_stage_{stage}_timeout_ms'] = solver_timeout_ms
    source_width, offset = shift_rows(grid, row_offset_columns, share_series, alternate_pmos, pad_edges, internal_gaps, spread_pairs, gap_columns)
    output.mkdir(parents=True, exist_ok=False)
    save(output/'config.json', config)
    save(output/'grid.json', grid)
    command = [str(tool),'--config',str(output/'config.json'),'--rules',str(rules),
               '--netlist',str(netlist),'--placement-input',str(output/'grid.json'),
               '--output',str(output/'native')]
    result = dict(stagedRouting=staged, command=command, placementReceipt=ref(receipt_path), timeoutSeconds=timeout,
                  gapColumns=sorted(gap_columns), outerNmosPairs=spread_pairs, internalGaps=internal_gaps, paddedEdges=pad_edges, standardFixedPlan=standard_fixed_plan, shareSeriesDiffusion=share_series, alternatingPmosFingers=alternate_pmos, sourceRowWidthColumns=source_width, rowOffsetColumns=offset,
                  timedOut=False, returnCode=None, eligibleForFlow=False,
                  inputs=[ref(Path(arg)) for arg in (command[0],command[2],command[4],command[6],command[8])])
    return execute_native_route(output,grid['cell_name'],command,timeout,result)


def execute_native_route(output, cell_name, command, timeout, result, env=None):
    log = output/'run.log'
    with log.open('w') as stream:
        try:
            run = subprocess.run(command, cwd=output, stdout=stream, stderr=subprocess.STDOUT, timeout=timeout, env=env)
            result['returnCode'] = run.returncode
        except subprocess.TimeoutExpired:
            result['timedOut'] = True
    report = output/'native/route'/f"{cell_name}_placement_replay.routing.json"
    if result['timedOut']:
        result['status'] = 'process-time-limit'
    elif report.is_file():
        native = read(report)
        result.update(status='native-route-reported', nativeRoute=ref(report),
                      outcome=native['outcome'], reason=native['reason_code'], feasibility=native['feasibility'])
        if result['returnCode']==0 and native['outcome']=='ROUTED':
            try:
                result['routedGds'] = collect_native_stream(report,native,cell_name+'_placement_replay')
            except (ValueError,OSError,subprocess.SubprocessError) as error:
                result.update(status='gds-readback-failed',error=str(error))
    else:
        lines = log.read_text(errors='replace').splitlines()
        failures = [line.removeprefix('SKY130_LOCAL_FIXED_REJECT ')
                    for line in lines if line.startswith('SKY130_LOCAL_FIXED_REJECT ')]
        if result['returnCode'] and failures and 'Error: placement replay failed: source-bound local fixed geometry rejected' in lines:
            result.update(status='fixed-geometry-rejected', geometryFailures=failures)
        else:
            result['status'] = 'missing-native-route-report'
    result['log'] = ref(log)
    receipt = output/'execution.json'
    save(receipt, result)
    print(json.dumps(dict(nativeRouteExecution=ref(receipt),status=result['status'])),flush=True)
    if result['timedOut']:
        return 124
    return result['returnCode'] or (0 if result.get('routedGds') else 1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('placement', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--timeout-seconds', type=int, default=150)
    parser.add_argument('--height', type=int, choices=(7,9), default=7, help='Required row height of the verified placement')
    parser.add_argument('--row-offset-columns', type=int, help='Signed PMOS shift relative to NMOS in columns (negative is left, default: source row width)')
    parser.add_argument('--outer-nmos-pairs', action='store_true', help='Place the two NMOS series pairs at opposite ends of the eight aligned PMOS fingers')
    parser.add_argument('--gap-columns', nargs='+', type=int, choices=range(1,8), help='Add empty columns after these original gate positions (1 to 7)')
    parser.add_argument('--internal-gaps',action='store_true',help='Add a gap after each aligned NMOS AB pair')
    parser.add_argument('--pad-edges',action='store_true',help='Insert one empty placement column at each end of both rows')
    parser.add_argument('--staged-routing', action='store_true', help='Try native base, relaxed and negotiation stages; solver timeout applies per stage')
    parser.add_argument('--standard-fixed-plan', action='store_true', help='Use the native standard fixed-layer planner')
    parser.add_argument('--alternate-pmos-fingers', action='store_true', help='Alternate A and B across all eight PMOS fingers')
    parser.add_argument('--share-series-diffusion', action='store_true', help='Share adjacent NMOS diffusion within each AB series pair')
    parser.add_argument('--solver-timeout-ms', type=int, help='Override the native solver base timeout in milliseconds')
    args = parser.parse_args()
    if args.timeout_seconds < 1:
        parser.error('timeout must be positive')
    raise SystemExit(route(args.placement.resolve(), args.output.resolve(), args.timeout_seconds, args.solver_timeout_ms, height=args.height, row_offset_columns=args.row_offset_columns, share_series=args.share_series_diffusion, alternate_pmos=args.alternate_pmos_fingers, standard_fixed_plan=args.standard_fixed_plan, pad_edges=args.pad_edges, internal_gaps=args.internal_gaps, staged=args.staged_routing, spread_pairs=args.outer_nmos_pairs, gap_columns=args.gap_columns or ()))
