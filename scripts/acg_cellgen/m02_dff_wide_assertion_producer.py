"""Publish a supplemental wide-pulse assertion arc without replacing the original pulse sweep."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import load, read, ref, save
from m02_async_output_arc import add_arc, measure, sta_assertion
from m02_dff_quiet_producer import produce as produce_previous


def measurement(request):
    report=load(request['wideAssertionEvidence'])
    parent=load(report['request'])
    require('extractedAssertionEvidence' not in request and all(request.get(k)==v for k,v in parent.items())
            and parent['extractedPulseEvidence']==request['extractedPulseEvidence'],
            'Wide assertion belongs to a different pulse or cell')
    observed=measure(request,load(report['extra']))
    require(observed==report['measurement'],'Wide assertion waveform replay differs')
    return observed


def verify_wide(request,lib,stored,folder):
    observed=measurement(request)
    require(observed==stored['wideAssertion'],'Stored wide assertion measurement differs')
    return sta_assertion(request,lib,observed,folder)


def produce(request_file,output):
    request=read(request_file)
    source=dict(request)
    binding=source.pop('wideAssertionEvidence',None)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        previous=Path(tmp)/'request.json'
        save(previous,source)
        with contextlib.redirect_stdout(io.StringIO()):
            produce_previous(previous,stage)
        lib=stage/'candidate.lib'
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        if binding:
            observed=measurement(request)
            lib.write_text(add_arc(request,lib,observed))
            result['measurement']['wideAssertion']=observed
            manifest['measurementSources']['wideAssertionEvidence']=binding
            sta_assertion(request,lib,observed,Path(tmp)/'sta')
        result['request']=manifest['inputRequest']=ref(request_file)
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(lib))
        save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],
            result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    produce(args.input.resolve(),args.output.resolve())
