"""Generate a native interdigit placement from the selected M02 buffer schematic."""
import argparse
from copy import deepcopy
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from arrangement_replay_probe import grid_hash
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_interdigit_nand_placement import ARCHIVE


def buffer_netlist(cell):
    cfg = load(cell['config'])
    profile = load(cfg['nativeProfile'])
    if 'generation' in profile:
        net = profile['generation']['netlist']
    else:
        net = load(cfg['layoutGeneration']['request'])['cell']['netlist']
        if net['sha256'] != profile['sourceHashes']['netlist']:
            raise ValueError('Retained schematic differs from the buffer profile')
    return checked(net)


def generate(campaign, height, output):
    catalog = read(campaign/'sampled-cell-identities.json')['catalog']
    cell, = [c for c in load(catalog)['cells'] if (c['height'], c['function']) == (height, 'BUF')]
    source = buffer_netlist(cell)
    generate_interdigit_placement(height, output, catalog, source, cell['subckt'])


def generate_interdigit_placement(height, output, catalog, source, master):
    hashes = read(ARCHIVE/'receipt.json')['inputHashes']
    def archived(name):
        return checked(dict(path=str(ARCHIVE/name), sha256=hashes[name]))
    config = read(archived('config.json'))
    if config['placement_only'] is not True or config['tech'] != 'sky130':
        raise ValueError('Expected SKY130 placement-only profile')
    config['track_num'] = height
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)/'work'
        work.mkdir()
        save(work/'config.json', config)
        cmd = [str(archived('autocell')), '--config', 'config.json', '--rules',
               str(archived('rules.json')), '--netlist', str(source)]
        def run(name, extra):
            with (work/(name+'.log')).open('w') as log:
                subprocess.run([*cmd, '--output', name, '--placement-output', name+'.json', *extra],
                               cwd=work, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
        run('base', [])
        base = read(work/'base.json')
        target = deepcopy(base)
        row, = target['grid']['rows']
        sides = ('pmos', 'nmos')
        dummy = next(f for side in sides for f in row[side] if f['name'] == 'dummy')
        orders = {}
        for side in sides:
            fingers = [f for f in row[side] if f['name'] != 'dummy']
            gates = list(dict.fromkeys(f['gate'] for f in fingers))
            if len(gates) != 2:
                raise ValueError('Buffer row requires two gate groups')
            first, second = ([f for f in fingers if f['gate'] == gate] for gate in gates)
            if len(first) != len(second):
                raise ValueError('Unequal finger counts for buffer gate groups')
            ordered = [f for pair in zip(first, second) for f in pair]
            orders[side] = [[f['gate'] for f in values] for values in (fingers, ordered)]
            row[side] = [v for f in ordered for v in (f, dummy)][:-1]
        if len(orders['pmos'][1]) < 4:
            raise ValueError('No interleavable PMOS groups')
        width = max(len(row[s]) for s in sides)
        for side in sides:
            row[side] += [dummy]*(width-len(row[side]))
        row['width'] = target['grid']['cell_width'] = width
        target['cell_width_cpp'] = width+2
        target['parent_placement_hash'] = base['placement_hash']
        target['placement_hash'] = grid_hash(target['grid'])
        save(work/'requested.json', target)
        run('replay', ['--placement-input', 'requested.json'])
        actual = read(work/'replay.json')
        verification = read(work/'replay.json.verification.json')
        if (actual['track_num'] != height or actual['cell_name'] != master
                or actual['grid'] != target['grid'] or actual['source_identity_v2'] != base['source_identity_v2']
                or verification['hard_gate_pass'] is not True or verification['phase'] != 'PRE_ROUTE'):
            raise ValueError('Native readback differs from requested placement')
        def artifact(name):
            return dict(path=str(output/name), sha256=ref(work/name)['sha256'])
        save(work/'source-readback.json', dict(catalog=catalog, netlist=ref(source), base=artifact('base.json'),
             placement=artifact('replay.json'), verification=artifact('replay.json.verification.json'),
             orders=orders, stage='placement-only'))
        work.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('height', type=int, choices=(7, 9))
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    generate(args.campaign.resolve(), args.height, args.output.resolve())
