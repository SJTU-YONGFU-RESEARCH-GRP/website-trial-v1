"""Build a platform DFF from its web-selected parent and repeated clock measurements."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref, save
from research_admission import checked


def produce(request_file, output):
    import os
    import pwd
    import subprocess
    import sys
    try:
        from m02_dff_clock_width_view import probe
        from m02_joint_clock_liberty import replace_clock_width
        from m02_selected_clock_state_windows import replay_export
    except ModuleNotFoundError as exc:
        if exc.name not in {'libcharx','yaml','pydantic'}:
            raise
        default = Path(pwd.getpwuid(os.getuid()).pw_dir)/'LibCharX/.venv/bin/python'
        interpreter = Path(os.environ.get('M02_LIBCHARX_PYTHON') or default)
        if Path(sys.executable).absolute()==interpreter.absolute():
            raise
        subprocess.run([str(interpreter),str(Path(__file__).resolve()),'--input',str(request_file),
                        '--output',str(output)],check=True)
        return
    request = read(request_file)
    bindings = request.pop('clockStateEvidence')
    require(bindings and set(bindings)<= {'high','low'}, 'Invalid clock evidence polarities')
    reports = {}
    proofs = {}
    for level,binding in sorted(bindings.items()):
        proof = load(binding)
        report = load(proof['measurement'])
        require(report['level']==level and load(report['request'])==request,
                'Clock measurement belongs to another request or polarity')
        reports[level] = replay_export(binding)
        proofs[level] = proof
    first = next(iter(reports.values()))
    web = load(first['qualification'])
    assembly = load(load(web['library'])['preparation']['assembly']['manifest'])
    parent, = [row for row in assembly['selection']['cells'] if row['masterName']==request['master']]
    evidence = parent['evidence']
    manifest = load(evidence['charManifest'])
    result = load(manifest['outputs']['result'])
    pair = load(evidence['pathComparison'])
    require(result['accepted'] and load(result['request'])==request==load(manifest['inputRequest'])
            and result['liberty']['sha256']==parent['liberty']['sha256']==pair['selectedLibertySha256']
            and pair['requestSha256']==result['request']['sha256'], 'Parent DFF product differs')
    require(all(r['qualification']==first['qualification'] and proofs[k]['workflow']==parent['workflowId']
                and r['published']['openstaPs']==first['published']['openstaPs']
                for k,r in reports.items()), 'Clock limits refer to different selections')
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        workspace = Path(temp)
        stage = workspace/'product'
        (stage/'paired').mkdir(parents=True)
        original = first['published']['openstaPs']
        updated = dict(original)
        for level,report in reports.items():
            updated[level] = report['bracket']['passPs']
        for side,parent_view in [('selected',parent['liberty']),('direct',evidence['directLiberty']),
                                 ('independent',evidence['independentLiberty'])]:
            parent_text = checked(parent_view).read_text()
            text = parent_text
            for level,proof in proofs.items():
                view = proof['views'][side]
                single = replace_clock_width(parent_text,request,level,original[level],updated[level])
                require(view['parent']==parent_view and checked(view['liberty']).read_text()==single,
                        'Clock view differs from authenticated parent')
                text = replace_clock_width(text,request,level,original[level],updated[level])
            dest = stage/('candidate.lib' if side=='selected' else 'paired/'+side+'.lib')
            dest.write_text(text)
            for level,width in updated.items():
                probe(request,dest,level,width,workspace)
        result['measurement']['clockState'] = {
            level:dict(source=bindings[level],boundsPs=[r['bracket']['failPs'],r['bracket']['passPs']])
            for level,r in reports.items()}
        result['producer'] = manifest['producer'] = ref(Path(__file__).resolve())
        result['request'] = manifest['inputRequest'] = ref(request_file)
        result['liberty'] = dict(ref(stage/'candidate.lib'),path=str(output/'candidate.lib'))
        manifest['measurementSources']['clockStateEvidence'] = bindings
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
