"""Build a DFF platform product using the selected cell's repeated state measurements."""
import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, ref, save
from m02_dff_state_liberty import ARCS, export
from research_admission import checked, read_json


def produce(request_file, output):
    request = read(request_file)
    binding = request.pop('stateDataEvidence')
    path = checked(binding)
    proof = read_json(binding)
    if request != read_json(proof['request']) or request['master'] != proof['master']:
        raise ValueError('State-data evidence belongs to another request')
    web = read_json(proof['qualification'])
    cell = read_json(web['releaseReadback'])['cells'][proof['master']]
    if read_json(cell['template']) != request:
        raise ValueError('Selected template differs from the state-data parent')
    jobs = []
    for arc in ARCS:
        job = read_json(proof['repeatedMeasurements'][arc])
        del job['measurement']
        if (job['qualification'] != proof['qualification'] or job['request'] != proof['request']
                or job['master'] != proof['master'] or job['arc'] != arc
                or job['source'] != request['extractedDataEvidence']['arcs'][arc]):
            raise ValueError('Repeated measurement belongs to another selection')
        jobs.append(job)
    if export(jobs, path.parents[3]).get('manifest') != binding:
        raise ValueError('Cannot rebuild the selected state library')
    library = read_json(web['library'])
    assembly = read_json(library['preparation']['assembly']['manifest'])
    parent, = [item for item in assembly['selection']['cells'] if item['masterName'] == request['master']]
    manifest = read_json(parent['evidence']['charManifest'])
    result = read_json(manifest['outputs']['result'])
    pair = read_json(parent['evidence']['pathComparison'])
    if (result['master'] != request['master'] or read_json(result['request']) != request
            or manifest['outputs']['liberty']['sha256'] != parent['liberty']['sha256']):
        raise ValueError('Parent producer output differs from the selected cell')
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'stage'
        (stage/'paired').mkdir(parents=True)
        for side, view in proof['views'].items():
            destination = 'candidate.lib' if side == 'selected' else 'paired/'+side+'.lib'
            copyfile(checked(view['liberty']), stage/destination)
        manifest['producer'] = result['producer'] = ref(Path(__file__).resolve())
        manifest['inputRequest'] = result['request'] = ref(request_file)
        manifest['measurementSources']['stateDataEvidence'] = binding
        result['measurement']['stateData'] = dict(source=binding, boundsPs=proof['boundsPs'])
        result['liberty'] = dict(ref(stage/'candidate.lib'), path=str(output/'candidate.lib'))
        pair['requestSha256'] = result['request']['sha256']
        pair['selectedLibertySha256'] = result['liberty']['sha256']
        for side in ('direct','independent'):
            manifest['pathComparison'][side] = pair['views'][side] = dict(sha256=ref(stage/'paired'/(side+'.lib'))['sha256'])
        manifest['pathComparison']['comparison'] = dict(sha256=save(stage/'paired/comparison.json',pair)['sha256'])
        saved = save(stage/'result.json',result)
        manifest['outputs'] = dict(liberty=result['liberty'],result=dict(saved,path=str(output/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    produce(args.input.resolve(), args.output.resolve())
