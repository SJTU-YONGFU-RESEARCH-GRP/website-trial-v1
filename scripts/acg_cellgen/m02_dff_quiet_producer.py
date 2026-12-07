"""Extend the bound DFF normal-power release with twelve measured leakage states."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_power_producer import produce as produce_power
from m02_dff_quiet_leakage_view import build, probe
from m02_ibex_finish_from_floorplan import checked


def measured(request):
    evidence = request['extractedQuietEvidence']
    proof = load(evidence)
    index = checked(proof['measurement'])
    publication = checked(read(index)['inputs']['publication']).parent
    parent = read(publication/'request.json')
    require({k:v for k,v in request.items() if k!='extractedQuietEvidence'} == parent,
            'Quiet states belong to another timing, power or physical request')
    require('normalPower' in load(parent['extractedInputLoadEvidence']), 'Missing base normal power')
    require(ref(checked(proof['baseLiberty']))==read(publication/'published-check.json')['liberty'],
            'Quiet states use a different published base library')
    return proof,index,publication


def verify_quiet(request,library,stored):
    proof,index,publication = measured(request)
    with TemporaryDirectory() as tmp:
        view=Path(tmp)/'view'
        build(index,publication,view)
        require(read(view/'verification.json')==proof,'Measured quiet states differ from bound view')
        raw=read(index)['states']
        rows={k:(raw[k]['state'],w) for k,w in proof['openstaWatts'].items()}
        values=probe(library,request,rows,Path(tmp))
    result=dict(source=request['extractedQuietEvidence'],openstaWatts=values)
    require(result==stored.get('quietLeakage'),'Selected library quiet-state readback differs')
    return values


def produce(request_file,output):
    request=read(request_file)
    binding = measured(request) if 'extractedQuietEvidence' in request else None
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        source=(binding[2]/'request.json') if binding else request_file
        with contextlib.redirect_stdout(io.StringIO()):
            produce_power(source,stage)
        lib=stage/'candidate.lib'
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        if binding:
            proof,index,publication=binding
            require(sha(lib)==proof['baseLiberty']['sha256'],'Rebuilt base Liberty differs')
            view=Path(tmp)/'view'
            build(index,publication,view)
            require(read(view/'verification.json')==proof,'Quiet-state replay differs')
            lib.write_bytes((view/'candidate.lib').read_bytes())
            result['measurement']['quietLeakage']=dict(source=request['extractedQuietEvidence'],openstaWatts=proof['openstaWatts'])
            manifest['measurementSources']['quietLeakage']=request['extractedQuietEvidence']
        manifest['producer']=result['producer']=ref(Path(__file__))
        manifest['inputRequest']=result['request']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(lib))
        save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    produce(args.input.resolve(),args.output.resolve())
