"""Replay a 7T interdigit buffer placement at the widths of a verified 9T source."""
import argparse
import re
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from arrangement_replay_probe import grid_hash
from m02_7t_dff_catalog import load, read, ref
from m02_buffer_placement import buffer_netlist
from m02_ibex_finish_from_floorplan import checked, save
from m02_interdigit_buffer_route import finish_route
from m02_interdigit_nand_placement import ARCHIVE
from m02_interdigit_nand_route import execute_native_route


def device_widths(source):
    result = {}
    for line in source.splitlines():
        if not line.startswith('X'):
            continue
        fields = line.split()
        model = fields[5]
        width, = [v for v in fields[6:] if re.fullmatch(r'w=[0-9.]+u',v)]
        result.setdefault(model,set()).add(width)
    if len(result)!=2 or any(len(values)!=1 for values in result.values()):
        raise ValueError('Expected a single width for each buffer device model')
    return {model:next(iter(values)) for model,values in result.items()}


def probe(campaign, prior, donor, timeout, donor_order=False, left_padding=0, cluster_input=False):
    if left_padding < 0:
        raise ValueError("Left padding must be nonnegative")
    catalog = read(campaign/'sampled-cell-identities.json')['catalog']
    cell, = [c for c in load(catalog)['cells'] if (c['height'],c['function'])==(7,'BUF')]
    source = buffer_netlist(cell)
    previous = read(prior)
    router, config, rules, schematic, placement = map(checked,previous['inputs'])
    if source != schematic or read(config)['track_num']!=7:
        raise ValueError('Prior route must use the selected 7T buffer source')
    donor_cell, = [c for c in load(catalog)['cells'] if (c['height'],c['function'])==(9,'BUF')]
    record = read(donor)
    if checked(record['original']) != buffer_netlist(donor_cell):
        raise ValueError('Width donor belongs to another 9T source')
    sizes = device_widths(checked(record['variant']).read_text())
    original = source.read_text()
    if sizes.keys()!=device_widths(original).keys():
        raise ValueError('The buffer models differ')
    lines = original.splitlines(keepends=True)
    for i,line in enumerate(lines):
        if line.startswith('X'):
            lines[i] = re.sub(r'\bw=[0-9.]+u\b',sizes[line.split()[5]],line)
    folder = Path(mkdtemp(prefix='width-probe-',dir=prior.parent))
    variant = folder/'cell.sp'
    variant.write_text(''.join(lines))
    hashes = read(ARCHIVE/'receipt.json')['inputHashes']
    binary = checked(dict(path=str(ARCHIVE/'autocell'),sha256=hashes['autocell']))
    place_config = read(checked(dict(path=str(ARCHIVE/'config.json'),sha256=hashes['config.json'])))
    place_config.update(track_num=7,placement_only=True)
    save(folder/'config.json',place_config)
    base_cmd = [str(binary),'--config',str(folder/'config.json'),'--rules',str(rules),'--netlist',str(variant)]
    def place(name,extra):
        with (folder/(name+'.log')).open('w') as log:
            subprocess.run([*base_cmd,'--output',name,'--placement-output',name+'.json',*extra],
                           check=True,cwd=folder,stdout=log,stderr=subprocess.STDOUT,timeout=90)
        return read(folder/(name+'.json'))
    base = place('base',[])
    old = read(placement)
    grid = old['grid']
    for side in ('pmos','nmos'):
        available = [f.copy() for f in base['grid']['rows'][0][side] if f['name']!='dummy']
        for finger in grid['rows'][0][side]:
            if finger['name']=='dummy':
                continue
            match = next(f for f in available if (f['name'],f['gate'])==(finger['name'],finger['gate']))
            if sorted((match['left'],match['right']))!=sorted((finger['left'],finger['right'])):
                raise ValueError('Finger connectivity changed')
            finger['width'] = match['width']
            available.remove(match)
        if available:
            raise ValueError('New width changed folding')
    if donor_order:
        donor_route = read(donor.parent/'routed/execution.json')
        inputs = [checked(binding) for binding in donor_route['inputs']]
        if inputs[3]!=checked(record['variant']) or inputs[4]!=donor.parent/'verified.json':
            raise ValueError('9T finger order belongs to a different donor')
        template = read(inputs[4])
        if template['track_num']!=9 or template['cell_name']!=cell['subckt']:
            raise ValueError('Expected the verified 9T buffer placement')
        row, = grid['rows']
        reference, = template['grid']['rows']
        for side in ('pmos','nmos'):
            fingers = [f for f in row[side] if f['name']!='dummy']
            dummy = next(f for f in row[side] if f['name']=='dummy')
            ordered = []
            for slot in reference[side]:
                if slot['name']=='dummy':
                    ordered.append(dummy)
                    continue
                left, gate, right = ['n1' if slot[k]=='net_1' else slot[k] for k in ('left','gate','right')]
                finger = next(f for f in fingers if f['gate']==gate and sorted((f['left'],f['right']))==sorted((left,right)))
                fingers.remove(finger)
                ordered.append(dict(finger,left=left,right=right))
            if fingers:
                raise ValueError('Donor omits a 7T finger')
            row[side] = ordered
        row['width'] = grid['cell_width'] = reference['width']
    if cluster_input:
        row, = grid['rows']
        sides = ('nmos','pmos')
        order = {side:[f for f in row[side] if f['name']!='dummy'] for side in sides}
        if [[f['gate'] for f in order[s]] for s in sides] != [['n1','A'],['n1','A','n1','A']]:
            raise ValueError('Expected alternating buffer gates in both rows')
        slots = [i for i in range(row['width']) if any(row[s][i]['name']!='dummy' for s in sides)]
        sequence = ['nmos','pmos','pmos','nmos','pmos','pmos']
        if len(slots)!=len(sequence):
            raise ValueError('Input clustering requires six separate occupied columns')
        for side in sides:
            dummy = next(f for f in row[side] if f['name']=='dummy')
            row[side] = [dummy.copy() for _ in range(row['width'])]
        for slot,side in zip(slots,sequence):
            row[side][slot] = order[side].pop(0)
    if left_padding:
        row, = grid['rows']
        for side in ('pmos','nmos'):
            dummy = next(f for f in row[side] if f['name']=='dummy')
            row[side] = [dummy.copy() for _ in range(left_padding)] + row[side]
        row['width'] = grid['cell_width'] = len(row['pmos'])
    target = dict(base,grid=grid,parent_placement_hash=base['placement_hash'],
                  cell_width_cpp=grid['cell_width']+2,placement_hash=grid_hash(grid))
    save(folder/'requested.json',target)
    replay = place('verified',['--placement-input','requested.json'])
    check = read(folder/'verified.json.verification.json')
    if (replay['grid']!=grid or replay['source_identity_v2']!=base['source_identity_v2']
            or check['phase']!='PRE_ROUTE' or not check['hard_gate_pass']):
        raise ValueError('Native placement replay did not verify the new source')
    cmd = [str(router),'--config',str(config),'--rules',str(rules),'--netlist',str(variant),
           '--placement-input',str(folder/'verified.json'),'--output',str(folder/'native')]
    result=dict(command=cmd,clusterInput=cluster_input,leftPadding=left_padding,prior=ref(prior),donor=ref(donor),donorOrder=ref(inputs[4]) if donor_order else None,source=ref(source),variant=ref(variant),
                placement=ref(folder/'verified.json'),verification=ref(folder/'verified.json.verification.json'),
                inputs=[ref(Path(cmd[i])) for i in (0,2,4,6,8)],eligibleForFlow=False,
                timeoutSeconds=timeout,timedOut=False,returnCode=None)
    status = execute_native_route(folder,cell['subckt'],cmd,timeout,result)
    return finish_route(campaign,folder,status,timeout,7,True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('campaign','prior','donor'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--timeout',type=int,default=45)
    parser.add_argument('--donor-order',action='store_true',help='Also reproduce the 9T gate columns and terminal orientations')
    parser.add_argument('--left-padding',type=int,default=0,help='Insert empty placement columns before the leftmost gate')
    parser.add_argument('--cluster-input',action='store_true',help='Place the NMOS input gate between the two PMOS input gates')
    args=parser.parse_args()
    if args.timeout<1:
        parser.error('timeout must be positive')
    raise SystemExit(probe(args.campaign.resolve(),args.prior.resolve(),args.donor.resolve(),args.timeout,args.donor_order,args.left_padding,args.cluster_input))
