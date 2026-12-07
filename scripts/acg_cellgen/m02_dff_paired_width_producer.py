"""Publish a pulse-width extension of a DFF with paired power and quiet-state measurements."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_selected_quiet_producer import produce as parent_produce
from m02_dff_paired_clock_width_views import paired_views, require, checked


def extends_paired(request):
    proof=request.get('clockWidthEvidence')
    return bool(proof and 'fullEventLoadEvidence' in request and
                load(load(proof)['request'])=={k:v for k,v in request.items() if k!='clockWidthEvidence'})


def produce(request_file,output):
    request=read(request_file)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        tmp=Path(temp)
        stage=tmp/'stage'
        bound=extends_paired(request)
        if bound:
            proof_file=checked(request['clockWidthEvidence'])
            proof=read(proof_file)
            source=checked(proof['request'])
            path=checked(next(iter(proof['bounds'].values()))['source']).parent
            release=checked(read(path/'workflow.json')['delivery']).parent
            views=paired_views(release,proof_file,tmp/'views')['views']
        parent_produce(source if bound else request_file,stage)
        manifest=read(stage/'manifest.json')
        result=read(stage/'result.json')
        if bound:
            pair=read(stage/'paired/comparison.json')
            for side,row in views.items():
                dest=stage/'candidate.lib' if side=='selected' else stage/'paired'/(side+'.lib')
                require(ref(dest)['sha256']==row['parent']['sha256'],'Different paired parent '+side)
                dest.write_bytes(checked(row['liberty']).read_bytes())
                if side!='selected':
                    pair['views'][side]=dict(sha256=row['liberty']['sha256'])
            widths=dict(source=request['clockWidthEvidence'],openstaPs=views['selected']['openstaPs'])
            pair.update(requestSha256=ref(request_file)['sha256'],selectedLibertySha256=ref(stage/'candidate.lib')['sha256'],
                        clockWidths=widths)
            comparison=save(stage/'paired/comparison.json',pair)
            manifest['pathComparison']=dict(**pair['views'],comparison=dict(sha256=comparison['sha256']))
            result['measurement']['clockWidths']=widths
            result['records']+=len(widths['openstaPs'])
            result['limitations'].append(proof['scope'])
            manifest['measurementSources']['clockWidths']=request['clockWidthEvidence']
        result['producer']=manifest['producer']=ref(Path(__file__).resolve())
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(ref(stage/'candidate.lib'),path=str(output/'candidate.lib'))
        rr=save(stage/'result.json',result)
        manifest.update(recordCount=result['records'],limitations=result['limitations'],outputs=dict(
            liberty=result['liberty'],result=dict(rr,path=str(output/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('input','output'):
        parser.add_argument('--'+name,required=True,type=Path)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
