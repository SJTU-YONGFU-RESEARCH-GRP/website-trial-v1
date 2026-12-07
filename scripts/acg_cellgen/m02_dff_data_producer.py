"""Publish four replayed post-layout D-input arcs for a single DFF coordinate."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from cts_arc_domain_v1 import timing_groups
from dff_producer import ref, require, sha
from m02_7t_dff_catalog import load, read, save
from m02_dff_pulse_producer import produce as base_produce
from m02_ibex_finish_from_floorplan import checked
from m02_release_data_constraints import replay
from support_role_resolver import attr, lib_groups

ARCS = {kind+'-'+edge for kind in ('setup','hold') for edge in ('rise','fall')}


def data_proof(request):
    original = dict(request)
    evidence = original.pop('extractedDataEvidence')
    require(set(evidence)=={'baseRequest','arcs'} and set(evidence['arcs'])==ARCS,
            'Four measured data arcs required')
    require(load(evidence['baseRequest'])==original, 'Data evidence selects another DFF request')
    rows = {}
    for arc, binding in sorted(evidence['arcs'].items()):
        kind,edge = arc.split('-')
        source = checked(binding)
        record = replay(source.parent,evidence['baseRequest'],kind,edge)
        require(record['result']==binding and record['status']=='bracketed','Data boundary unresolved')
        rows[arc] = record
    return rows


def render(text,request,proof):
    require(attr(text,'time_unit')=='1ns','Unsupported DFF Liberty units')
    body = lib_groups(text,'cell')[request['master']]
    pin = lib_groups(body,'pin')[request['pins']['D']]
    updated = pin
    for kind in ('setup','hold'):
        group, = [g for g in timing_groups(pin) if attr(g,'timing_type')==kind+'_rising']
        require(attr(group,'related_pin')==request['pins']['CLK'],'Different related clock')
        new_group = group
        for edge in ('rise','fall'):
            pattern = r'('+edge+r'_constraint\s*\(scalar\)\s*\{\s*values\s*\(\s*")[^"]+("\s*\)\s*;\s*\})'
            ps = proof[kind+'-'+edge]['failPassBracketPs'][1]
            new_group,count = re.subn(pattern,lambda m:m[1]+format(ps/1000,'.12g')+m[2],new_group)
            require(count==1,'Expected a single scalar constraint')
        require(updated.count(group)==1,'Ambiguous timing block')
        updated = updated.replace(group,new_group)
    require(text.count(pin)==1,'Ambiguous data pin')
    return text.replace(pin,updated)


def produce(request_file,output):
    request = read(request_file)
    base = dict(request)
    evidence = base.pop('extractedDataEvidence',None)
    proof = data_proof(request) if evidence is not None else None
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'stage'
        base_file = Path(tmp)/'request.json'
        save(base_file,base)
        with contextlib.redirect_stdout(io.StringIO()):
            base_produce(base_file,stage)
        result = read(stage/'result.json')
        manifest = read(stage/'manifest.json')
        liberty = stage/'candidate.lib'
        if proof is not None:
            liberty.write_text(render(liberty.read_text(),request,proof))
            result['measurement']['extractedData']=proof
            result['limitations']=[s for s in result['limitations'] if not s.startswith('Setup/hold measured on source.')]
            result['limitations'].append('D-input setup and hold use the passing post-layout boundary at the measured load, slew and PVT.')
            manifest['measurementSources']['extractedDataEvidence']=evidence
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(liberty))
        save(stage/'result.json',result)
        manifest.update(limitations=result['limitations'],outputs=dict(liberty=result['liberty'],
            result=dict(path=str(output/'result.json'),sha256=sha(stage/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)
    print(json.dumps(dict(status='DFF_PRODUCER_READY',manifest=ref(output/'manifest.json'))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
