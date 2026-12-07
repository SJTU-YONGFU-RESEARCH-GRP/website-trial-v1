"""Merge four published latch coordinates, then run the platform library preflight."""
import argparse
import subprocess
from pathlib import Path

from m02_7t_dff_catalog import load, read, ref
from m02_bind_coordinate_templates import publish
from m02_verify_latch_publication import check

EXPECTED = {(f'ibex_latch_n_{height}t', scale) for height in (7, 9) for scale in (0.95, 1.05)}


def published_points(directories):
    points = {}
    for directory in directories:
        directory = directory.resolve()
        proof = read(directory / 'published-check.json')
        key = (proof.get('cell'), proof.get('scale'))
        if key not in EXPECTED or key in points:
            raise ValueError(f'Unexpected or duplicate latch coordinate {key}')
        if not proof.get('testedHighPulse'):
            raise ValueError(f'Latch publication lacks a verified isolation control for {key}')
        if check(directory / 'workflow', directory / 'producer') != proof:
            raise ValueError(f'Stored publication has changed for {key}')
        if ref(directory / 'request.json')['sha256'] != proof['request']:
            raise ValueError(f'Catalog input differs from the published latch for {key}')
        points[key] = directory
    if set(points) != EXPECTED:
        raise ValueError(f'Missing published latch coordinates {sorted(EXPECTED - points.keys())}')
    return points


def published_dffs(directories, catalog=None):
    from m02_publish_dff_release import check as check_dff
    points = {}
    entries = read(catalog/'experimental-catalog.json')['cells'] if catalog else []
    for directory in directories:
        directory = directory.resolve()
        check_dff(directory,verify_existing=True)
        request = read(directory/'request.json')
        master,scale = request['master'],request['sourceProvenance']['thresholdVariant']['scale']
        key = (master,scale)
        if key in points:
            raise ValueError(f'Duplicate DFF publication for {key}')
        if catalog:
            entry, = [row for row in entries if row['master']==master and row['function']==request['function']]
            selected = load(entry['config'])['charRuntime']['coordinateTemplates'][scale]
            if selected != ref(directory/'request.json') or load(selected) != request:
                raise ValueError(f'Catalog selects a different DFF publication for {key}')
        points[key] = directory
    return points


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('seed', type=Path, help='Catalog with the measured DFF templates')
    parser.add_argument('loader_receipt', type=Path)
    parser.add_argument('out', type=Path, help='New directory for catalog and preflight evidence')
    parser.add_argument('publications', nargs='+', type=Path)
    parser.add_argument('--dff-publication',action='append',type=Path,default=[],
                        help='Also include a platform-published DFF release measurement (repeatable)')
    args = parser.parse_args()
    points = published_points(args.publications)
    out = args.out.resolve()
    out.mkdir()
    directories=list(points.values())
    directories.extend(published_dffs(args.dff_publication).values())
    publish(args.seed.resolve(), out/'catalog', directories)
    script = Path(__file__).with_name('m02-current-catalog-preflight.mjs').resolve()
    subprocess.run(['node','--import','tsx',str(script),str(out/'catalog'),
                    str(args.loader_receipt.resolve()),str(out/'preflight.json')],
                   cwd=script.parents[2],check=True)
    receipt = read(out/'preflight.json')
    coords = sorted(coord for group in receipt['groups'] for coord in group['coordinates'])
    if (coords != ['h7-v095','h7-v105','h9-v095','h9-v105'] or
            not all(group['ready'] and not group['issues'] for group in receipt['groups'])):
        raise ValueError(f'Platform library preflight incomplete: {out / "preflight.json"}')


if __name__ == '__main__':
    main()
