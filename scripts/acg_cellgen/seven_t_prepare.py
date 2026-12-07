#!/usr/bin/env python3
"""Prepare the frozen 7T source-derivative request and its referenced inputs.

Reads only the retained real 7T inverter evidence (GDS/netlist/LEF/layer-map) and the pinned
shared LEF writer, writes the two derived netlists, and emits a hash-bound
`acg.seven-t-derivative.v1` request into a fresh work directory.

CLI: seven_t_prepare.py --evidence <7T evidence dir> --work <fresh work dir>
                        [--derivative-evidence <dir>] [--writer <pinned lef_writer.py>]
"""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

DEFAULT_EVIDENCE = '/home/duhaochen/AI-Core-Workshop/evidence/acg-stepped-well-7t-lef-v1'
DEFAULT_WRITER = ('/home/duhaochen/AI-Core-Workshop/evidence/'
                  'acg-research-buffer-2inv-v1/sources/lef_writer.py')
WRITER_SHA = '468848d62d0bd1a0b87656cf93fde52ed6414773cdeac25012d224be987e8330'
PARENT_GDS_SHA = '74216061affcacdba48262bebe3c3b7032c3141c5f8b8beb4246d7d86ef97302'
PARENT_SOURCE_SHA = '47a45e7287afe4a09734fba85f046086d8f8e5b82eced6f09c1235d0618d30e1'
PARENT_LEF_SHA = '486806c06dae6e6f17ba67f19fc97fe003202f901c606a4d7611ea6ae542233f'

TIEHI_SP = """.subckt seven_t_tiehi_inv_v1 HI VDD VSS
*.PININFO HI:O VDD:B VSS:B
XMP0 HI VSS VDD VDD sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u
XMN0 HI VSS VSS VSS sky130_fd_pr__nfet_01v8 w=0.65u l=0.15u
.ends seven_t_tiehi_inv_v1
"""
TIELO_SP = """.subckt seven_t_tielo_inv_v1 LO VDD VSS
*.PININFO LO:O VDD:B VSS:B
XMP0 LO VDD VDD VDD sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u
XMN0 LO VDD VSS VSS sky130_fd_pr__nfet_01v8 w=0.65u l=0.15u
.ends seven_t_tielo_inv_v1
"""


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def ref(path):
    return {'path': str(Path(path).resolve()), 'sha256': sha(path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', default=DEFAULT_EVIDENCE)
    parser.add_argument('--work', required=True)
    parser.add_argument('--derivative-evidence', default=None,
                        help='copy the published derivative evidence (defaults to work parent)')
    parser.add_argument('--writer', default=DEFAULT_WRITER)
    args = parser.parse_args()
    evidence = Path(args.evidence)
    work = Path(args.work)
    if work.exists():
        raise SystemExit('fresh work directory required: ' + str(work))
    for name, expected in (('candidate.gds', PARENT_GDS_SHA), ('cell.sp', PARENT_SOURCE_SHA),
                           ('candidate.lef', PARENT_LEF_SHA)):
        path = evidence / name
        if not path.is_file():
            raise SystemExit('missing retained parent file: ' + str(path))
        if sha(path) != expected:
            raise SystemExit('retained parent hash differs: ' + str(path))
    if not Path(args.writer).is_file() or sha(args.writer) != WRITER_SHA:
        raise SystemExit('pinned LEF writer missing or hash differs')
    (work / 'input' / 'parent').mkdir(parents=True)
    (work / 'input' / 'derivative').mkdir()
    (work / 'input' / 'cell').mkdir()
    parent_gds = work / 'input' / 'parent' / 'candidate.gds'
    parent_sp = work / 'input' / 'parent' / 'cell.sp'
    parent_lef = work / 'input' / 'parent' / 'candidate.lef'
    shutil.copyfile(evidence / 'candidate.gds', parent_gds)
    shutil.copyfile(evidence / 'cell.sp', parent_sp)
    shutil.copyfile(evidence / 'candidate.lef', parent_lef)
    layer_map = work / 'input' / 'derivative' / 'layer-map.json'
    shutil.copyfile(evidence / 'layer-map.json', layer_map)
    writer = work / 'input' / 'derivative' / 'lef_writer.py'
    shutil.copyfile(args.writer, writer)
    tiehi = work / 'input' / 'cell' / 'tiehi.sp'
    tielo = work / 'input' / 'cell' / 'tielo.sp'
    tiehi.write_text(TIEHI_SP)
    tielo.write_text(TIELO_SP)
    request = {
        'schemaVersion': 'acg.seven-t-derivative.v1',
        'mode': 'parent-gate-bridge',
        'parent': {'gds': ref(parent_gds), 'source': ref(parent_sp), 'lef': ref(parent_lef)},
        'layerMapSource': ref(layer_map),
        'derivedLayerMap': {
            'schemaVersion': 'acg.lef.layer-map.v3',
            'name': 'seven-t-source-bound-tie-cut-aware',
            'scope': 'Derived 7T research ties: exact connected conductor and cut ownership, '
                     'no native legal-placement qualification',
        },
        'frame': {'dbuUm': 0.00025, 'nominalSizeNm': [6780, 2100], 'siteWidthNm': 30,
                  'siteHeightNm': 2100, 'rowCount': 1},
        'bridgeLayer': [68, 20],
        'lefWriter': ref(writer),
        'cells': [
            {
                'name': 'seven_t_tiehi_inv_v1',
                'output': 'HI',
                'function': '1',
                'gateSupply': 'VSS',
                'netlist': ref(tiehi),
                'bridgeBoxNm': [460, 600, 650, 1110],
                'probePointsNm': {'A': [1015, 1400], 'Y': [1515, 875],
                                  'VDD': [1695, 2150], 'VSS': [1695, 0]},
            },
            {
                'name': 'seven_t_tielo_inv_v1',
                'output': 'LO',
                'function': '0',
                'gateSupply': 'VDD',
                'netlist': ref(tielo),
                'bridgeBoxNm': [4400, 1250, 4605, 1500],
                'probePointsNm': {'A': [4515, 900], 'Y': [1515, 875],
                                  'VDD': [1695, 2150], 'VSS': [1695, 0]},
            },
        ],
    }
    request_path = work / 'input' / 'derivative' / 'request.json'
    request_path.write_text(json.dumps(request, indent=2) + '\n')
    print(json.dumps({'request': str(request_path), 'sha256': sha(request_path),
                      'parentGdsSha256': sha(parent_gds), 'parentSourceSha256': sha(parent_sp),
                      'parentLefSha256': sha(parent_lef),
                      'tiehiNetlistSha256': sha(tiehi), 'tieloNetlistSha256': sha(tielo)}, indent=2))


if __name__ == '__main__':
    main()
