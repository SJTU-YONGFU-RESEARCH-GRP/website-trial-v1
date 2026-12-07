"""Replay retained M02 combinational measurements using independently frozen producers."""
import argparse
import json
from pathlib import Path

from measured_characterization_v1 import verify_bridge
from research_admission import checked


def replay(release, archive):
    producers = {}
    for key, name, digest in (
        ('bridge', 'char_bridge.py', '59a436329d25fe7936b62981af8feb9edbf31230c3603137c9ddbff3fd22e052'),
        ('scanLibchar', 'scan_libchar.py', '793ee8bdf3452ad0dc2276d48dfd3eaaed462ff410cf74c7809ba5c22cf54bda'),
    ):
        ref = {'path': str(archive / digest / name), 'sha256': digest}
        checked(ref)
        producers[key] = ref

    rows = []
    for point in ('h7-v095', 'h7-v105', 'h9-v095', 'h9-v105'):
        chain = json.loads((release / 'platform-support-recipe-v2' / (point + '-chain.json')).read_text())
        root = Path(chain['work']) / 'storage/candidate-preparations' / chain['response']['data']['id']
        snapshot, = root.glob('qualification/*/measured-workflows-*.json')
        cells = json.loads(snapshot.read_text())['cells']
        if sorted(cell['workflowId'] for cell in cells) != sorted(chain['workflowIds']):
            raise ValueError('workflow membership differs')
        manifest = json.loads((release / (point + '-support-report-plan-v1/candidate-manifest.json')).read_text())
        selected = manifest['sources']['treatment']['liberty']
        for cell in cells:
            ref = cell['evidence']['characterization']
            report = json.loads(checked(ref).read_text())
            a = report.get('artifacts', {})
            row = dict(point=point, master=cell['masterName'], workflow=cell['workflowId'],
                       schema=report['schemaVersion'], report=ref)
            rows.append(row)
            if report['schemaVersion'] != 'acg.char-bridge-result.v1' or a.get('bridgeScriptSha256') != producers['bridge']['sha256']:
                row['status'] = 'outside-combinational-replay'
                continue
            expected = dict(conditions=json.loads(a['characterizationConditionsCanonicalJson']),
                            gds=a['gds'], extractedNetlist=a['extractedNetlist'], producerSources=producers)
            try:
                if cell['gds']['sha256'] != a['gds']['sha256']:
                    raise ValueError('workflow GDS differs')
                proof = verify_bridge(ref, selected, expected, manifest['sources']['treatment']['lef'])
                row['supplyAnnotations'] = proof['supplyAnnotations']
                row.update(status='verified', metrics=proof['metricCount'], maxDifference=proof['maxRelativeDifference'])
            except (ValueError, OSError, KeyError) as exc:
                row.update(status='failed', reason=str(exc))
                if str(exc).startswith('selected Liberty cell differs from measured cell:'):
                    original = verify_bridge(ref, cell['liberty'], expected)
                    row['originalLibertyReplay'] = dict(metrics=original['metricCount'],
                                                        maxDifference=original['maxRelativeDifference'])
    return dict(producers=producers, cells=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release', type=Path)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    print(json.dumps(replay(args.release.resolve(), args.archive.resolve()), indent=2))
