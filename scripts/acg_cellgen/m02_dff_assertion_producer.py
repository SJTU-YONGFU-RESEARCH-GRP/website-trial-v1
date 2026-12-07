"""Publish measured reset/set assertion delay alongside existing DFF timing."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import ref, require, sha
from m02_7t_dff_catalog import read, save
from m02_async_output_arc import add_arc, measure
from m02_dff_clock_producer import produce as produce_clock


def produce(request_file,output):
    request=read(request_file)
    base=dict(request)
    binding=base.pop('extractedAssertionEvidence',None)
    if binding is not None:
        require(binding==base.get('extractedPulseEvidence'),'Assertion must select the pulse sweep')
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage=Path(temp)/'stage'
        base_file=Path(temp)/'request.json'
        save(base_file,base)
        with contextlib.redirect_stdout(io.StringIO()):
            produce_clock(base_file,stage)
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        liberty=stage/'candidate.lib'
        if binding is not None:
            measurement=measure(request)
            liberty.write_text(add_arc(request,liberty,measurement))
            result['measurement']['extractedAssertion']=measurement
            manifest['measurementSources']['extractedAssertionEvidence']=binding
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(liberty))
        save(stage/'result.json',result)
        manifest.update(outputs=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
