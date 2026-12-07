"""Produce a platform DFF with measured data constraints and the repeated async state limit."""
import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import read, ref, save
from m02_async_state_liberty import build
from m02_dff_state_producer import produce as produce_data
from research_admission import checked, read_json


def produce(request_file, output):
    req = read(request_file)
    binding = req.pop('asyncStateEvidence')
    proof = read_json(binding)
    if (req.pop('stateDataEvidence') != proof['stateData'] or req != read_json(proof['request'])
            or req['master'] != proof['master']):
        raise ValueError('Pulse evidence belongs to another DFF or parent data measurement')
    data_manifest = checked(proof['stateData'])
    release = data_manifest.parents[5]
    if build(release,checked(proof['pulseMeasurement']),checked(binding).parent) != binding:
        raise ValueError('Pulse export differs from rebuilt Liberty views')
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        tmp = Path(tmp)
        source = tmp/'data-request.json'
        save(source,dict(req,stateDataEvidence=proof['stateData']))
        stage = tmp/'producer'
        produce_data(source,stage)
        result,manifest,pair = [read(stage/name) for name in ('result.json','manifest.json','paired/comparison.json')]
        for side,view in proof['views'].items():
            dest = stage/('candidate.lib' if side=='selected' else 'paired/'+side+'.lib')
            if ref(dest)['sha256'] != view['source']['sha256']:
                raise ValueError('Parent DFF timing view differs from the pulse source')
            copyfile(checked(view['liberty']),dest)
        result['measurement']['asyncState'] = dict(source=binding,boundsPs=proof['boundsPs'])
        result['producer'] = manifest['producer'] = ref(Path(__file__).resolve())
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['liberty'] = dict(ref(stage/'candidate.lib'),path=str(output/'candidate.lib'))
        manifest['measurementSources']['asyncStateEvidence'] = binding
        pair['requestSha256'] = result['request']['sha256']
        pair['selectedLibertySha256'] = result['liberty']['sha256']
        for side in ('direct','independent'):
            manifest['pathComparison'][side] = pair['views'][side] = dict(sha256=ref(stage/'paired'/(side+'.lib'))['sha256'])
        manifest['pathComparison']['comparison'] = dict(sha256=save(stage/'paired/comparison.json',pair)['sha256'])
        saved = save(stage/'result.json',result)
        manifest['outputs'] = dict(liberty=result['liberty'],result=dict(saved,path=str(output/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args = parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
