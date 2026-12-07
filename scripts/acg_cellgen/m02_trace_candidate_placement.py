"""Trace a stored candidate to measured CTS rail contacts and report library differences."""
import argparse
import json
from pathlib import Path

from m02_finish_replayed_pair import library_identity, checked, read, ref
from m02_official_geometry_source import verify_selected


def stored(root, prefix, digest):
    return checked(dict(path=str(root/f'{prefix}-{digest}.json'), sha256=digest))


def trace(chain_file, verification_file, pair, rails):
    chain, verification = read(chain_file), read(verification_file)
    candidate = chain['view']['data']['id']
    row, = chain['checks']['data']
    if row['candidateId'] != candidate:
        raise ValueError('Qualification row belongs to a different candidate')
    root = Path(chain['work'])/'storage/candidate-preparations'/candidate/'qualification'/row['id']
    matching = [p for p in root.glob('verification-*.json') if read(p) == verification]
    if len(matching) != 1:
        raise ValueError("Expected one matching verification in candidate storage")
    archived, = matching
    stored(root, 'verification', archived.stem.removeprefix('verification-'))
    admission = stored(root, 'admission', verification['admissionSha256'])
    plan_file = stored(root/'plans', 'qualification', verification['planSha256'])
    plan = read(plan_file)
    libs = library_identity(pair)
    if libs['coordinate'] != chain['coordinate']:
        raise ValueError('Selected coordinate differs from placement')
    geometry, = [c for c in verification['checks'] if (c['branch'],c['capability'],c['status']) ==
                 ('reference','geometryPhysical','pass')]
    record, = geometry['proof']['records']
    facts = verify_selected(record['facts']['report'], plan, geometry['proof']['masters'])
    if facts != record['facts']:
        raise ValueError('Archived official geometry differs from source replay')
    official = libs['placedViews']['official']
    for role, leaf in [('lef','lef/sky130_fd_sc_hd_merged.lef'),('commonGds','gds/sky130_fd_sc_hd.gds')]:
        if official[role]['sha256'] != facts['files']['flow/platforms/sky130hd/'+leaf]['source']['sha256']:
            raise ValueError('Official placed view differs from verified source: '+role)
    if official['liberty']['sha256'] != plan['branches']['reference']['liberty']['sha256']:
        raise ValueError('Official timing library differs')
    branches = {}
    for side, branch in [('official','reference'),('research','treatment')]:
        directory = pair/side
        cts = read(directory/'cts.json')
        if cts['placement'] != ref(directory/'placed.json'):
            raise ValueError('Stale placement reference')
        database = checked(cts['output'])
        clock = read(directory/'clock-readback.json')
        proof_file = rails/(side+'.json')
        proof = read(proof_file)
        m = proof['measurement']
        if (proof['branch'] != side or proof['database'] != ref(database) or clock['database'] != ref(database)
                or not m['passed'] or m['failures'] or m['checkedPins'] != 2*clock['instances']
                or sum(m['verifiedByOrientation'].values()) != m['checkedPins']):
            raise ValueError('Rail measurement differs from selected CTS placement: '+side)
        candidate_views = dict(plan['branches'][branch], commonGds=plan['common']['gds'])
        matches = {role:ref(checked(view))['sha256'] == libs['placedViews'][side][role]['sha256']
                   for role,view in candidate_views.items()}
        branches[branch] = dict(placedViews=libs['placedViews'][side], candidateViewByteMatches=matches,
                                railReceipt=ref(proof_file), **proof)
    return dict(candidate=candidate, qualificationId=row['id'], coordinate=libs['coordinate'],
                verification=ref(archived), admission=ref(admission), plan=ref(plan_file),
                sourceStructures=len(facts['verifiedStructures']), library=libs['libraryReceipt'],
                branches=branches, scope='CTS placement provenance and main rail contacts only')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('chain','verification','pair','rails'):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    print(json.dumps(trace(args.chain,args.verification,args.pair.resolve(),args.rails.resolve()),indent=2))
