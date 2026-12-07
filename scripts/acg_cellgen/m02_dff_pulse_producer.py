#!/usr/bin/env python3
"""Publish an extracted low-pulse measurement alongside the selected DFF timing arcs."""
import argparse
import contextlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import dff_producer
from dff_producer import ref, require, sha
from m02_7t_dff_catalog import read, save
from m02_verify_async_pulse import verify_sweep


def produce(request_file, output):
    payload=read(request_file)
    original=dict(payload)
    binding=original.pop('extractedPulseEvidence',None)
    pulse=None
    if binding is not None:
        require(original.get('releaseEvidence') and original['timingSource']=='measured-on-source'
                and not original.get('pulseEvidence'),'pulse requires selected extracted DFF release arcs')
        pulse=verify_sweep({k:v for k,v in original.items() if k!='releaseEvidence'},binding)
    require(not output.exists(),'producer destination already exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        base_request=Path(tmp)/'base.json'
        save(base_request,original)
        with contextlib.redirect_stdout(io.StringIO()):
            dff_producer.run(base_request,stage)
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        library=stage/'candidate.lib'
        if pulse is not None:
            text=library.read_text()
            pin='    pin ('+original['pins']['async']+') { direction : input;'
            require(text.count(pin)==1 and 'min_pulse_width_low' not in text and 'time_unit : "1ns"' in text,
                    'unsupported async pin or Liberty units')
            library.write_text(text.replace(pin,pin+'\n      min_pulse_width_low : %.12g;'%(pulse['passPs']/1000)))
            result['measurement']['extractedPulse']=pulse
            result['records']+=1
            result['limitations']=[s for s in result['limitations'] if s!='Async reset minimum pulse width was not measured on this source.']
            result['limitations'].append('Asynchronous low-pulse limit uses the passing endpoint at the sampled load, slew and PVT.')
            manifest['measurementSources']['extractedPulseEvidence']=binding
        result['measurement']['baseProducer']=ref(Path(dff_producer.__file__))
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(library))
        save(stage/'result.json',result)
        manifest.update(recordCount=result['records'],limitations=result['limitations'],
            outputs=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
