"""Route one of the verified buffer placements under matching conditions."""
import argparse
from arrangement_replay_probe import grid_hash
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_buffer_placement import buffer_netlist, generate
from m02_interdigit_nand_placement import ARCHIVE
from m02_interdigit_nand_route import STEPPED_ROUTER, execute_native_route


def separate(grid, edge_columns, interleave_rows, share_supply, nmos_group=None):
    row, = grid['grid']['rows']
    dummy = next(finger for finger in row['nmos'] if finger['name']=='dummy')
    # Separate gate columns across the rows and leave two empty columns between islands.
    sides = ('nmos', 'pmos')
    active = {side: [f for f in row[side] if f['name'] != 'dummy'] for side in sides}
    if nmos_group:
        if nmos_group not in ('center','ends') or interleave_rows or share_supply or len(active['pmos'])!=4 or len(active['nmos'])!=2:
            raise ValueError('Grouped placement requires two isolated NMOS and four PMOS fingers')
        sequence = (['pmos','pmos','nmos','nmos','pmos','pmos'] if nmos_group=='center'
                    else ['nmos','pmos','pmos','pmos','pmos','nmos'])
    elif interleave_rows:
        sequence = [side for i in range(max(map(len, active.values())))
                    for side in ('pmos', 'nmos') if i < len(active[side])]
    else:
        sequence = [side for side in sides for _ in active[side]]
    slots = []
    for index, side in enumerate(sequence):
        within_row = sequence[:index].count(side)
        join = share_supply and within_row % 2 == 1
        step = 1 if join else 3
        slots.append(slots[-1] + step if slots else 0)
        if share_supply:
            finger = active[side][within_row]
            rail = 'VSS' if side == 'nmos' else 'VDD'
            inward = 'left' if join else 'right'
            if rail not in (finger['left'], finger['right']):
                raise ValueError('Buffer device lacks expected supply terminal')
            if finger[inward] != rail:
                finger['left'], finger['right'] = finger['right'], finger['left']
    width = slots[-1]+1
    for side in sides:
        row[side] = [dummy]*width
        side_slots = [slot for slot, owner in zip(slots, sequence) if owner == side]
        for slot, finger in zip(side_slots, active[side]):
            row[side][slot] = finger
    for side in ('nmos','pmos'):
        row[side] = [dummy]*edge_columns + row[side] + [dummy]*edge_columns
    row['width'] = grid['grid']['cell_width'] = len(row['pmos'])
    grid['cell_width_cpp'] = row['width']+2
    grid['parent_placement_hash'] = grid['placement_hash']
    grid['placement_hash'] = grid_hash(grid['grid'])


def route(campaign, case, timeout, separate_rows=False, height=9, *, edge_columns=0,
          standard_fixed_plan=False, interleave_rows=False, share_supply=False, staged=False, nmos_group=None):
    if edge_columns < 0 or ((edge_columns or interleave_rows or share_supply or nmos_group) and not separate_rows):
        raise ValueError('Row interleaving and edge padding require separated rows and nonnegative padding')
    if share_supply and interleave_rows:
        raise ValueError('Shared diffusion pairs require adjacent devices in each row')
    folder = campaign/'interdigit-buffer-placement-v1'/f'h{height}'
    if not folder.exists():
        generate(campaign, height, folder)
    receipt = folder/'source-readback.json'
    row = read(receipt)
    design = read(campaign/'sampled-cell-identities.json')
    if row['catalog'] != design['catalog']:
        raise ValueError('Buffer placement belongs to another catalog')
    cell, = [c for c in load(row['catalog'])['cells'] if (c['height'],c['function'])==(height,'BUF')]
    source = buffer_netlist(cell)
    if ref(source)!=row['netlist']:
        raise ValueError('Buffer source differs from selected catalog')
    placement = checked(row[case])
    grid = read(placement)
    reference = load(row['base'])
    verification = load(row['verification'])
    if (grid['track_num']!=height or grid['cell_name']!=cell['subckt']
            or grid['source_identity_v2']!=reference['source_identity_v2']
            or verification['phase']!='PRE_ROUTE' or not verification['hard_gate_pass']):
        raise ValueError('Buffer placement differs from verified source')
    hashes = read(ARCHIVE/'receipt.json')['inputHashes']
    config = load(dict(path=str(ARCHIVE/'config.json'),sha256=hashes['config.json']))
    rules = checked(dict(path=str(ARCHIVE/'rules.json'),sha256=hashes['rules.json']))
    config.update(track_num=height,placement_only=False,experimental_sky130_local_fixed_plan=not standard_fixed_plan)
    if staged:
        config.update(routing_stage_enable=True, routing_stage_relaxed_timeout_ms=10000,
                      routing_stage_negotiation_timeout_ms=10000)
    out = Path(mkdtemp(prefix=case+'-route-',dir=folder))
    if separate_rows:
        separate(grid, edge_columns, interleave_rows, share_supply, nmos_group)
        placement = out/'separated.json'
        save(placement,grid)
    settings = out/'config.json'
    save(settings,config)
    cmd = [str(checked(STEPPED_ROUTER)),'--config',str(settings),'--rules',str(rules),
           '--netlist',str(source),'--placement-input',str(placement),'--output',str(out/'native')]
    result = dict(command=cmd,placementReceipt=ref(receipt),placementCase=case,separateRows=separate_rows,
                  edgeColumns=edge_columns, standardFixedPlan=standard_fixed_plan,
                  interleaveRows=interleave_rows, shareSupply=share_supply, stagedRouting=staged,nmosGroup=nmos_group,
                  timeoutSeconds=timeout,timedOut=False,returnCode=None,eligibleForFlow=False,
                  inputs=[ref(Path(cmd[i])) for i in (0,2,4,6,8)])
    status = execute_native_route(out,grid['cell_name'],cmd,timeout,result)
    return finish_route(campaign,out,status,timeout,height,separate_rows)


def finish_route(campaign,out,status,timeout,height,separate_rows):
    if status==124:
        from m02_interdigit_route_readback import capture_native_query
        from m02_interdigit_boolean_replay import replay
        capture = capture_native_query(out/'execution.json',campaign/'interdigit-nand-placement-v1',30)
        replay(checked(capture),out/'first-stage-feasibility.json',30000)
        feasibility = read(out/'first-stage-feasibility.json')['status']
        if height == 7 and feasibility == 'unsat':
            from m02_buffer_net_feasibility import diagnose
            diagnose(checked(capture), out/'net-conflicts.json')
        if separate_rows and feasibility == 'sat':
            from m02_buffer_spacing_route import route as spacing_route
            return spacing_route(checked(capture),timeout)
    if status==0:
        from m02_buffer_route_pv import check_route
        return check_route(out/'execution.json')
    return status


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('case',choices=('base','placement'))
    parser.add_argument('--staged-routing', action='store_true', help='Enable native relaxed and negotiation stages')
    parser.add_argument('--nmos-group',choices=('center','ends'),help='Place NMOS between the PMOS pairs or at opposite ends')
    parser.add_argument('--share-supply', action='store_true', help='Share adjacent buffer devices’ supply diffusion')
    parser.add_argument('--interleave-rows', action='store_true', help='Alternate PMOS and NMOS islands along the row')
    parser.add_argument('--standard-fixed-plan', action='store_true', help='Use the native standard fixed-wire plan')
    parser.add_argument('--edge-columns', type=int, default=0, help='Add empty columns at each edge of separated rows')
    parser.add_argument('--height', choices=(7,9), type=int, default=9)
    parser.add_argument('--timeout-seconds',type=int,default=60)
    parser.add_argument('--separate-rows',action='store_true',help='Use disjoint gate columns and increase island spacing')
    args = parser.parse_args()
    if args.timeout_seconds<1:
        parser.error('timeout must be positive')
    raise SystemExit(route(args.campaign.resolve(),args.case,args.timeout_seconds,args.separate_rows,args.height,
                          edge_columns=args.edge_columns, standard_fixed_plan=args.standard_fixed_plan,
                          interleave_rows=args.interleave_rows, share_supply=args.share_supply,
                          staged=args.staged_routing,nmos_group=args.nmos_group))
