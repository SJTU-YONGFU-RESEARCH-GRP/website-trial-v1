"""Read a sampled constant cell back from the campaign index and platform storage."""
import argparse
from pathlib import Path

from m02_buffer_placement import checked, load, read, ref, save
from m02_campaign_workflow import index
from m02_kpex_equivalence import equivalent
from m02_rc_endpoint_diagnosis import diagnose


def readback(campaign, point, role):
    row = index(campaign / 'sampled-cell-identities.json', campaign, selected_point=point)[point]
    publication_ref = row['publishedCells'][role]
    publication = load(publication_ref)
    measurement = load(publication['measurement'])
    workflow = load(publication['workflow'])
    if measurement['point'] != point or workflow['pointId'] != point or publication['entry']['function'] != role:
        raise ValueError('Cell or point differs between index and receipts')
    stage, = (s for s in workflow['workflow']['stages'] if s['kind'] == 'char-bridge')
    artifact, = (a for a in stage['artifacts'] if a['role'] == 'extractionEvidence')
    stored = ref(Path(workflow['storageRoot']) / artifact['relativePath'])
    if stored['sha256'] != artifact['sha256'] or stored['sha256'] != artifact['storedSha256']:
        raise ValueError('Stored extraction evidence changed')
    native = load(stored)
    measured = load(measurement['extraction'])
    for field in ('inputLvsDatabase', 'measuredExtraction', 'workerPythonHashSeed',
                  'capacitanceMergeOrder', 'extractor', 'ports', 'gdsSha256'):
        if native[field] != measured[field]:
            raise ValueError(f'Platform extraction differs at {field}')
    paths = [checked(item['rawExtractedNetlist']) for item in (measured, native)]
    counts = diagnose(paths)
    if not equivalent(*paths) or not counts['uniqueResistorMapping'] or any(
            counts[k][side] for k in ('R', 'C') for side in ('offlineOnly', 'platformOnly')):
        raise ValueError('Platform and measured RC networks differ')
    return dict(point=point, cell=role, publication=publication_ref, platformExtraction=stored,
                measurement=publication['measurement'], workflow=publication['workflow'],
                network=counts, publishedCells=sorted(row['publishedCells']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign', type=Path)
    parser.add_argument('point')
    parser.add_argument('role', choices=('TIEHI', 'TIELO'))
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = readback(args.campaign.resolve(), args.point, args.role)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save(args.output, result)
    print(result['publishedCells'], result['network']['nodeCounts'])
