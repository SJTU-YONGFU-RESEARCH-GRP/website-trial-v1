"""Package a verified release-state export for the native DFF platform workflow."""
import argparse
import os
from pathlib import Path
import pwd
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read, ref, save, load
from m02_ibex_finish_from_floorplan import checked
from m02_release_state_binding import resolve


def replay(request):
    parent,record = resolve(request)
    binding = record['source']
    manifest = load(binding)
    proof = checked(next(iter(manifest['measurements'].values())))
    work = proof.parents[2]
    role = parent['asyncControl']['kind']
    script = Path(__file__).with_name('m02_release_state_liberty.py')
    python = os.environ.get('M02_LIBCHARX_PYTHON') or str(Path(pwd.getpwuid(os.getuid()).pw_dir)/'LibCharX/.venv/bin/python')
    command = [python,str(script),str(checked(manifest['qualification'])),role,str(work)]
    for kind in sorted(manifest['measurements']):
        command.extend(['--kind',kind])
    result = subprocess.run(command,text=True,capture_output=True,check=True,timeout=100)
    require(ref(Path(result.stdout.strip()))==binding,'Published release export differs from replay')
    return parent,record,manifest


def produce(request_file,output):
    parent,record,proof = replay(read(request_file))
    web = load(proof['qualification'])
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    cell, = [c for c in assembly['selection']['cells'] if c['workflowId']==proof['workflow']]
    ev = cell['evidence']
    manifest = load(ev['charManifest'])
    result = load(manifest['outputs']['result'])
    pair = load(ev['pathComparison'])
    require(result['accepted'] and load(result['request'])==parent==load(manifest['inputRequest'])
            and result['master']==cell['masterName']==pair['master']==parent['master']
            and result['request']['sha256']==pair['requestSha256']
            and result['liberty']['sha256']==cell['liberty']['sha256']==pair['selectedLibertySha256'],
            'Different web-selected parent product')
    require(not output.exists(),'Product already exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)/'product'
        (stage/'paired').mkdir(parents=True)
        for side,source in [('selected',cell['liberty']),('direct',ev['directLiberty']),('independent',ev['independentLiberty'])]:
            view = proof['views'][side]
            require(view['source']==source,'Different measured parent view')
            dest = stage/('candidate.lib' if side=='selected' else 'paired/'+side+'.lib')
            copyfile(checked(view['liberty']),dest)
        result['measurement']['releaseState'] = record
        result['producer'] = manifest['producer'] = ref(Path(__file__).resolve())
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['liberty'] = dict(ref(stage/'candidate.lib'),path=str(output/'candidate.lib'))
        manifest['measurementSources']['releaseStateEvidence'] = record['source']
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
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
