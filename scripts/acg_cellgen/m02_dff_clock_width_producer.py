"""Publish a measured clock-width extension of the exact selected parent DFF."""
import argparse
import contextlib
import io
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import read, ref, save, load
from m02_dff_clock_width_view import build, probe
from m02_dff_loaded_clock_producer import produce as produce_parent
from m02_ibex_finish_from_floorplan import checked


def replay(request, tmp):
    base = dict(request)
    proof = load(base.pop('clockWidthEvidence'))
    require(read(checked(proof['request']))==base, 'clock widths belong to another source request')
    folders = [checked(r['source']).parent for r in proof['bounds'].values()]
    delivery = checked(read(folders[0]/'workflow.json')['delivery'])
    parent = read(delivery)
    if 'liberty' not in load(parent['inputs'])['pair'][base['master']]:
        # The selected web run acquired waveforms before assembling its view inputs.
        package = delivery.parent/'view-input/delivery.json'
        enriched = read(package)
        cell = load(enriched['inputs'])['pair'][base['master']]
        require(enriched['candidate'] == parent['candidate'] == proof['candidate']
                and enriched['qualification'] == parent['qualification']
                and cell['template'] == proof['request'] and cell['liberty'] == proof['baseLiberty'],
                'Packaged clock view differs from measured source')
        delivery = package
    view = tmp/'view'
    if delivery.parent.name == 'view-input':
        from m02_dff_pex_event import ROOT
        runtime = ROOT/'independent-ff-extension-v1/execution-v6/runtime'
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(runtime), os.environ.get('PYTHONPATH', '')]))
        subprocess.run([sys.executable, Path(__file__).with_name('m02_dff_clock_width_view.py'),
                        delivery.parent, base['master'], view, *folders], check=True, env=env)
    else:
        build(delivery.parent,base['master'],folders,view)
    new = read(view/'verification.json')
    require(all(new[k]==proof[k] for k in ('master','candidate','request','baseLiberty','scope'))
            and new['liberty']['sha256']==proof['liberty']['sha256']==sha(checked(proof['liberty']))
            and new['bounds'].keys()==proof['bounds'].keys(), 'clock view replay differs')
    for k, row in new['bounds'].items():
        original = proof['bounds'][k]
        require(all(row[t]==original[t] for t in ('source','failPassPs','openstaPs'))
                and row['openstaLog']['sha256']==sha(checked(original['openstaLog'])), 'clock width replay differs')
    return proof,view/'candidate.lib'


def verify(request,lib,stored):
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        proof, rebuilt = replay(request,tmp)
        require(sha(lib)==sha(rebuilt),'published Liberty differs from the measured view')
        values = {k:probe(request,lib,k,row['failPassPs'][1],tmp) for k,row in proof['bounds'].items()}
        result = dict(source=request['clockWidthEvidence'], openstaPs=values)
        require(result==stored['clockWidths'],'stored clock widths differ')
        return result


def produce(request_file,output):
    request = read(request_file)
    require(not output.exists(),'destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        tmp = Path(directory)
        stage = tmp/'stage'
        base = request_file
        if 'clockWidthEvidence' in request:
            proof,lib = replay(request,tmp)
            base = checked(proof['request'])
        with contextlib.redirect_stdout(io.StringIO()):
            produce_parent(base,stage)
        result,manifest = (read(stage/name) for name in ('result.json','manifest.json'))
        library = stage/'candidate.lib'
        if 'clockWidthEvidence' in request:
            require(sha(library)==proof['baseLiberty']['sha256'],'parent Liberty differs')
            library.write_bytes(lib.read_bytes())
            values = {k:v['openstaPs'] for k,v in proof['bounds'].items()}
            result['measurement']['clockWidths'] = dict(source=request['clockWidthEvidence'],openstaPs=values)
            result['records'] += len(values)
            result['limitations'].append(proof['scope'])
            manifest['measurementSources']['clockWidths'] = request['clockWidthEvidence']
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['producer'] = manifest['producer'] = ref(Path(__file__))
        result['liberty'] = dict(path=str(output/'candidate.lib'),sha256=sha(library))
        save(stage/'result.json',result)
        manifest.update(recordCount=result['records'],limitations=result['limitations'],outputs=dict(
            liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',required=True,type=Path)
    p.add_argument('--output',required=True,type=Path)
    args=p.parse_args()
    produce(args.input.resolve(),args.output.resolve())
