"""Publish two-path, relaxed-clock measurements with a previously verified DFF timing release."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from cts_arc_domain_v1 import timing_groups
from dff_producer import require, sha
from m02_7t_dff_catalog import load, read, ref, save
from m02_check_dff_clock_output import sta_clock_readback
from m02_dff_paired_clock_baseline import measure_cell
from m02_dff_wide_assertion_producer import produce as produce_previous
from m02_ibex_finish_from_floorplan import checked
from support_role_resolver import attr, lib_groups


def measurement(request):
    binding=request['pairedClockEvidence']
    report=load(binding)
    data=request['extractedDataEvidence']
    index=checked(report['dataIndex'])
    cell={'DFF_SET':'set','DFF_RESET':'reset'}[request['function']]
    inventory=read(index)
    if (report['cell']!=cell or inventory['cells'][cell]['request']!=data['baseRequest']
            or any(inventory['arcs'][cell+'-'+arc]['result']!=record for arc,record in data['arcs'].items())):
        raise ValueError('Clock measurement belongs to another DFF or data release')
    probes=report['directProbeDirectory']
    observed=measure_cell(index,cell,checked(binding).parent,True,Path(probes) if probes else None)
    if observed!=report or not observed['stable']:
        raise ValueError('Paired clock measurements differ by over 5 ps or are incomplete')
    return observed['arcs']


def render(request,library,measured):
    text=library.read_text()
    require(attr(text,'time_unit')=='1ns','Unsupported Liberty time unit')
    for edge in ('rise','fall'):
        for name,pct in [('lower',20),('upper',80)]:
            require(float(attr(text,'slew_'+name+'_threshold_pct_'+edge))==pct,'Unexpected slew threshold')
    pins=request['pins']
    q=lib_groups(lib_groups(text,'cell')[request['master']],'pin')[pins['Q']]
    group,=[g for g in timing_groups(q) if attr(g,'timing_type')=='rising_edge' and attr(g,'related_pin')==pins['CLK']]
    updated=group
    for edge,row in measured.items():
        for table,key in [('cell_'+edge,'measuredDelayPs'),(edge+'_transition','measuredSlewPs')]:
            pattern=r'('+table+r'\s*\(scalar\)\s*\{\s*values\s*\(\s*")[^"]+("\s*\)\s*;\s*\})'
            updated,n=re.subn(pattern,lambda m:m[1]+format(row[key]/1000,'.15g')+m[2],updated)
            require(n==1,'Expected one scalar clock output table')
    require(text.count(q)==1 and q.count(group)==1,'Ambiguous clock output')
    return text.replace(q,q.replace(group,updated))


def verify_paired(request,library,stored):
    measured=measurement(request)
    require(measured==stored['pairedClock'] and render(request,library,measured)==library.read_text(),
            'Published clock differs from measured delay or slew')
    return measured


def produce(request_file,output):
    request=read(request_file)
    source=dict(request)
    binding=source.pop('pairedClockEvidence',None)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        previous=Path(tmp)/'request.json'
        save(previous,source)
        with contextlib.redirect_stdout(io.StringIO()):
            produce_previous(previous,stage)
        library=stage/'candidate.lib'
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        if binding:
            require('extractedClockEvidence' not in source,'Selected clock already has published measurements')
            measured=measurement(request)
            library.write_text(render(request,library,measured))
            result['measurement']['pairedClock']=measured
            manifest['measurementSources']['pairedClockEvidence']=binding
            sta_clock_readback(request,library,measured,Path(tmp)/'sta')
        result['request']=manifest['inputRequest']=ref(request_file)
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(library))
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
