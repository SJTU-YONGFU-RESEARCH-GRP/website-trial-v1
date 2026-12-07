"""Publish two measured event-power views alongside the selected DFF timing library."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import read, ref, save
from m02_dff_full_load_producer import produce as produce_loads
from m02_dff_full_power_view import build
from m02_ibex_finish_from_floorplan import checked


def produce(request_file, output):
    request = read(request_file)
    output.parent.mkdir(parents=True,exist_ok=True)
    require(not output.exists(),'destination exists')
    with TemporaryDirectory(dir=output.parent) as tmp:
        root = Path(tmp)
        stage = root/'stage'
        produce_loads(request_file,stage)
        result = read(stage/'result.json')
        manifest = read(stage/'manifest.json')
        if 'fullEventLoadEvidence' in request:
            proof = checked(request['fullEventLoadEvidence'])
            folder = root/'views'
            build(proof,request['master'],folder)
            power = read(folder/'verification.json')
            paired = stage/'paired'
            paired.mkdir()
            views = {}
            records = {}
            for side,row in power['views'].items():
                dest = paired/(side+'.lib')
                dest.write_bytes(checked(row['liberty']).read_bytes())
                views[side] = dict(sha256=sha(dest))
                records[side] = {eid:event['joules'] for eid,event in row['events'].items()}
            compare = dict(schemaVersion='acg.dff-event-power-comparison.v1',master=request['master'],
                           requestSha256=sha(request_file),loadEvidenceSha256=sha(proof),
                           selectedLibertySha256=sha(stage/'candidate.lib'),eligibleForFlow=False,
                           views=views,pathRecords=records,relativeDifferences=power['relativeEnergyDifferences'])
            save(paired/'comparison.json',compare)
            manifest['pathComparison'] = dict(**views,comparison=dict(sha256=sha(paired/'comparison.json')))
            result['measurement']['pairedEventPower'] = dict(source=request['fullEventLoadEvidence'],events=36)
        result['producer'] = manifest['producer'] = ref(Path(__file__))
        result['liberty'] = dict(path=str(output/'candidate.lib'),sha256=sha(stage/'candidate.lib'))
        save(stage/'result.json',result)
        manifest['outputs'] = dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),
                                   sha256=sha(stage/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    produce(args.input.resolve(),args.output.resolve())
