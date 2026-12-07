"""Rebuild an ABAB NAND2 placement with the archived SKY130 native tool."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from arrangement_replay_probe import build
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save

ARCHIVE = Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-tx-arrangement-groundwork')


def generate(height, output):
    archive = read(ARCHIVE/'receipt.json')
    def source(name):
        return checked(dict(path=str(ARCHIVE/name), sha256=archive['inputHashes'][name]))
    binary = source('autocell')
    rules = source('rules.json')
    netlist = source('input/sky130_fd_sc_hd__nand2_2.sp')
    config = read(source('config.json'))
    if config['placement_only'] is not True or config['track_num'] != 9 or config['tech'] != 'sky130':
        raise ValueError('Unexpected archived native placement profile')
    config['track_num'] = height
    output.parent.mkdir(parents=True,exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)/'placement'
        work.mkdir()
        save(work/'config.json',config)
        command = [str(binary),'--config','config.json','--rules',str(rules),'--netlist',str(netlist)]
        for case in ('base','interdigit'):
            options = []
            if case == 'interdigit':
                save(work/'requested.json',build(read(work/'base.json'),'ABAB'))
                options = ['--placement-input','requested.json']
            with (work/(case+'.log')).open('w') as log:
                subprocess.run([*command,'--output',case,'--placement-output',case+'.json',*options],
                               check=True,cwd=work,stdout=log,stderr=subprocess.STDOUT,timeout=90)
        expected = read(work/'requested.json')
        native = read(work/'interdigit.json')
        if native['track_num'] != height or any(native[k] != expected[k] for k in
                ('tech','cell_name','source_identity_v2','cell_fingerprint','placement_hash','grid')):
            raise ValueError('Native replay differs from the requested transistor placement')
        report = read(work/'interdigit.json.verification.json')
        if report['phase']!='PRE_ROUTE' or report['hard_gate_pass'] is not True or report['cell_name']!=native['cell_name']:
            raise ValueError('Native pre-route verification failed')
        files = ['base.json','interdigit.json','requested.json','interdigit.json.verification.json','config.json']
        save(work/'receipt.json',dict(height=height,order='ABAB',stage='placement-only',eligibleForFlow=False,
             nativeTool=ref(binary),rules=ref(rules),netlist=ref(netlist),
             artifacts={name:ref(work/name)['sha256'] for name in files}))
        work.rename(output)


def verify_placement(height, output):
    receipt=read(output/'receipt.json')
    if (receipt['height'],receipt['order'],receipt['stage'])!=(height,'ABAB','placement-only'):
        raise ValueError('Stored placement has different height, order or stage')
    archive=read(ARCHIVE/'receipt.json')['inputHashes']
    for role,name in [('nativeTool','autocell'),('rules','rules.json'),('netlist','input/sky130_fd_sc_hd__nand2_2.sp')]:
        if receipt[role]!=dict(path=str(ARCHIVE/name),sha256=archive[name]):
            raise ValueError('Placement source differs: '+role)
        checked(receipt[role])
    required=['base.json','interdigit.json','requested.json','interdigit.json.verification.json','config.json']
    for name in required:
        checked(dict(path=str(output/name),sha256=receipt['artifacts'][name]))
    native=read(output/'interdigit.json')
    expected=build(read(output/'base.json'),'ABAB')
    report=read(output/'interdigit.json.verification.json')
    if (native['track_num']!=height or report['phase']!='PRE_ROUTE' or report['hard_gate_pass'] is not True
            or report['cell_name']!=native['cell_name'] or any(native[k]!=expected[k]
            for k in ('tech','source_identity_v2','placement_hash','grid','cell_fingerprint'))):
        raise ValueError('Archived native placement or pre-route verification differs')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('height',type=int,choices=(7,9))
    parser.add_argument('output',type=Path)
    parser.add_argument('--reuse-placement',action='store_true',help='Verify and reuse an existing native placement')
    parser.add_argument('--through-route',action='store_true',
                        help='Continue the selected placement through native stepped-well routing')
    parser.add_argument('--timeout-seconds',type=int,default=150,help='Native routing time limit')
    args=parser.parse_args()
    if args.through_route and args.timeout_seconds < 1:
        parser.error('Stepped-well routing requires a positive time limit')
    output=args.output.resolve()
    if args.reuse_placement and output.exists():
        verify_placement(args.height,output)
    else:
        generate(args.height,output)
    if args.through_route:
        from m02_interdigit_nand_route import route
        raise SystemExit(route(output,output/'stepped-well-route',args.timeout_seconds,height=args.height))
