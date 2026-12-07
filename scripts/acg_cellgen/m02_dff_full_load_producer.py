"""Publish all three input loads of a DFF from a fully replayed event inventory."""
import argparse
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from dff_producer import require, sha
from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_clock_width_producer import produce as parent_producer
from m02_dff_input_load import readback
from m02_ibex_finish_from_floorplan import checked


def inputs(request):
    proof_file = checked(request['fullEventLoadEvidence'])
    proof = read(proof_file)
    plan = load(proof['plan'])
    web = load(plan['qualification'])
    master = request['master']
    row = plan['cells'][master]
    cell = proof['cells'][master]
    require({k:v for k,v in request.items() if k != 'fullEventLoadEvidence'} == load(row['template'])
            and cell['publication'] == row['publication']
            and cell['baseLiberty'] == load(row['publication'])['liberty']
            and (plan['coordinate'],plan['candidate']) == (web['coordinate'],web['candidate'])
            == (proof['coordinate'],proof['candidate']), 'incorrect DFF source or candidate')
    view = cell['views']['direct']
    lib = proof_file.parent/view['file']
    require(lib.parent == proof_file.parent and lib.name == master+'-direct.lib'
            and sha(lib) == view['sha256'], 'incorrect direct Liberty view')
    from support_role_resolver import lib_groups
    pins=lib_groups(lib_groups(lib.read_text(),'cell')[master],'pin')
    for pin, group in view['pins'].items():
        values=re.findall(r'(?<![\w])capacitance\s*:\s*([^;]+);',pins[pin])
        require(len(values)==1 and float(values[0])==group['maximumPf'],
                'expected one measured capacitance on '+pin)
    return plan,row,cell,lib


def rebuild(request, directory):
    from m02_dff_complete_event_view import write_cell
    from m02_plan_dff_measurements import build
    plan,row,cell,_ = inputs(request)
    qualification = checked(plan['qualification'])
    library = checked(read(qualification)['library'])
    # The qualification may reuse a separate library, or a legacy release
    # may use an external web receipt. Bind the replay to the actual delivery.
    for release in (qualification.parent.parent, library.parent.parent):
        receipt = release/'delivery.json'
        if receipt.is_file() and read(receipt)['qualification']==plan['qualification']:
            break
    else:
        raise ValueError('No matching delivery for the measured web candidate')
    verified = build(release,[checked(i) for i in row['inventories']])
    require(verified['qualification'] == plan['qualification'] and verified['cells'][request['master']] == row,
            'selected DFF inventory differs from raw waveform replay')
    require(write_cell(request['master'],row,directory) == cell, 'reconstructed full-load cell differs')


def verify(request, library, measurement):
    from m02_archive_library_views import tokens
    from support_role_resolver import lib_groups
    from measured_characterization_v1 import check_library_context
    _,_,cell,lib = inputs(request)
    master = request['master']
    original, selected = lib.read_text(), library.read_text()
    check_library_context(selected, original)
    require(tokens(lib_groups(original,'cell')[master]) == tokens(lib_groups(selected,'cell')[master]),
            'published DFF body differs from the measured full-load view')
    values = readback(library,master,cell['views']['direct']['pins'])
    result = dict(source=request['fullEventLoadEvidence'],openstaPf=values)
    require(result == measurement['fullEventLoads'], 'published load readback differs')
    return result


def produce(request_file, output):
    request = read(request_file)
    require(not output.exists(),'destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        root=Path(tmp)
        stage=root/'stage'
        parent=request_file
        if 'fullEventLoadEvidence' in request:
            plan,row,cell,lib=inputs(request)
            parent=checked(row['template'])
            # The isolated worker HOME differs from the retained waveform fixture location.
            event=next(iter(row['replayed'].values()))
            comparison=load(load(event['eventEnergy'])['source'])
            analyzer=checked(comparison.get('analyzer') or comparison['inputs']['analyzer'])
            require(analyzer.parents[2].name=='dtco-m2-inputs', 'unexpected analyzer location')
            subprocess.run([sys.executable,__file__,'--replay-input',str(request_file),'--output',str(root)],
                           env=dict(os.environ,HOME=str(analyzer.parents[3])),check=True)
        parent_producer(parent,stage)
        result, manifest=(read(stage/n) for n in ('result.json','manifest.json'))
        library=stage/'candidate.lib'
        if 'fullEventLoadEvidence' in request:
            require(sha(library)==cell['baseLiberty']['sha256'],'rebuilt parent Liberty differs')
            library.write_bytes((root/lib.name).read_bytes())
            result['measurement']['fullEventLoads']=dict(source=request['fullEventLoadEvidence'],
                    openstaPf=cell['views']['direct']['openstaPf'])
            verify(request,library,result['measurement'])
            manifest['measurementSources']['fullEventLoadEvidence']=request['fullEventLoadEvidence']
        result['request']=manifest['inputRequest']=ref(request_file)
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(library))
        save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),
                                                    sha256=sha(stage/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--input',type=Path)
    mode.add_argument('--replay-input',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    if args.replay_input:
        rebuild(read(args.replay_input),args.output.resolve())
    else:
        produce(args.input.resolve(),args.output.resolve())
