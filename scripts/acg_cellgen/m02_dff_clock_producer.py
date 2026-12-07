"""Render extracted clock-to-Q delay and slew in the same Liberty as the measured data constraints."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from cts_arc_domain_v1 import timing_groups
from dff_producer import ref, require, sha
from m02_7t_dff_catalog import read, save
from m02_check_dff_clock_output import check_clock
from m02_dff_data_producer import produce as produce_data
from support_role_resolver import attr, lib_groups


def data_request(request):
    base=dict(request)
    source=base.pop('extractedClockEvidence',None)
    if source is not None:
        require(source==base['extractedDataEvidence'],'Clock and data select different waveforms')
    return base


def apply_clock(request,library):
    proof=check_clock(data_request(request),library)
    text=library.read_text()
    pins=request['pins']
    pin=lib_groups(lib_groups(text,'cell')[request['master']],'pin')[pins['Q']]
    group,=[g for g in timing_groups(pin) if attr(g,'timing_type')=='rising_edge' and attr(g,'related_pin')==pins['CLK']]
    updated=group
    for edge, row in proof['arcs'].items():
        for table,key in [('cell_'+edge,'measuredDelayPs'),(edge+'_transition','measuredSlewPs')]:
            pattern=r'('+table+r'\s*\(scalar\)\s*\{\s*values\s*\(\s*")[^"]+("\s*\)\s*;\s*\})'
            updated,count=re.subn(pattern,lambda m:m[1]+format(row[key]/1000,'.15g')+m[2],updated)
            require(count==1,'Expected one scalar clock output table')
    require(text.count(pin)==1 and pin.count(group)==1,'Ambiguous clock output group')
    library.write_text(text.replace(pin,pin.replace(group,updated)))
    return {edge:{k:r[k] for k in ('measuredDelayPs','measuredSlewPs','observations')} for edge,r in proof['arcs'].items()}


def verify_clock(request,lib,measurement):
    result=check_clock(data_request(request),lib)
    for edge,r in result['arcs'].items():
        if (measurement.get(edge)!={k:r[k] for k in ('measuredDelayPs','measuredSlewPs','observations')} or
                any(abs(r['selected'+k]-r['measured'+k])>0.001 for k in ('DelayPs','SlewPs'))):
            raise ValueError('Selected clock-to-Q or slew differs from waveform for '+edge)
    return result


def produce(request_file,output):
    request=read(request_file)
    base=data_request(request)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage=Path(temp)/'stage'
        base_file=Path(temp)/'request.json'
        save(base_file,base)
        with contextlib.redirect_stdout(io.StringIO()):
            produce_data(base_file,stage)
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        liberty=stage/'candidate.lib'
        if 'extractedClockEvidence' in request:
            result['measurement']['extractedClock']=apply_clock(request,liberty)
            manifest['measurementSources']['extractedClockEvidence']=request['extractedClockEvidence']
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
