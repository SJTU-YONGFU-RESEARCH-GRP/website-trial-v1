"""Publish authenticated normal-operation pin loads alongside the selected DFF timing."""
import argparse
import contextlib
import io
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import ref, require, sha
from m02_7t_dff_catalog import load, read, save
from m02_dff_assertion_producer import produce as produce_timing
from m02_dff_input_load import annotate, readback
from m02_ibex_finish_from_floorplan import checked


def replay_event(entry, folder):
    protocol = Path(__file__).resolve().with_name('m02_dff_pex_event.py')
    require(entry['protocol']['path'] == str(protocol) and read(folder/'inputs.json') == entry,
            'Unexpected event protocol or source inputs')
    # The protocol replays its supported historical revisions and compares the
    # complete inputs, decks, waveforms, integrated charges and measured report.
    # Its own revision check rejects other archived producer identities.
    analyzer = checked(entry['analyzer'])
    # The worker has a private HOME. Resolve the frozen input tree from the event receipt.
    spec = importlib.util.spec_from_file_location('m02_load_event_replay', protocol)
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    replay.AUDIT = analyzer.parents[2] / replay.AUDIT.relative_to(replay.ROOT)
    replay.ANALYZER = analyzer
    replay.run(checked(entry['request']), entry['index'], folder, True)


def measured_loads(request, text):
    binding=request['extractedInputLoadEvidence']
    result=load(binding)
    published=load(result['publication'])
    require(published['liberty']==result['baseLiberty'],'Load measurement used another published library')
    base=load(load(published['characterization'])['request'])
    require(all(request.get(k)==v for k,v in base.items()) and
            set(request)-set(base)<={'extractedInputLoadEvidence','extractedAssertionEvidence'},
            'Load measurement belongs to a different timing or physical request')
    roles=[]
    pairs=[]
    for pin, group in result['pins'].items():
        role,=[k for k in ('D','CLK') if request['pins'][k]==pin]
        roles.append('C' if role=='CLK' else 'D')
        for row in group['states']:
            reference=row['comparison']
            entry=load(reference)['inputs']
            require(load(entry['request'])==base,'Load event used a different extracted cell')
            replay_event(entry, checked(reference).parent)
            pairs.append(reference)
    require(roles,'No measured pin loads')
    updated,loads=annotate(text,request,pairs,roles)
    require(result['pins']==loads,'Recorded input capacitance differs from event waveforms')
    return updated,loads


def verify_view(request, library, stored):
    evidence=load(request['extractedInputLoadEvidence'])
    _,loads=measured_loads(request,checked(evidence['baseLiberty']).read_text())
    require(stored.get('extractedInputLoad')==loads,'Stored DFF load measurements differ')
    return readback(library,request['master'],loads)


def produce(request_file,output):
    request=read(request_file)
    base=dict(request)
    binding=base.pop('extractedInputLoadEvidence',None)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage=Path(temp)/'stage'
        source=Path(temp)/'request.json'
        save(source,base)
        with contextlib.redirect_stdout(io.StringIO()):
            produce_timing(source,stage)
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        lib=stage/'candidate.lib'
        if binding:
            with contextlib.redirect_stdout(io.StringIO()):
                updated,loads=measured_loads(request,lib.read_text())
            lib.write_text(updated)
            readback(lib,request['master'],loads)
            result['measurement']['extractedInputLoad']=loads
            manifest['measurementSources']['extractedInputLoadEvidence']=binding
        result['producer']=manifest['producer']=ref(Path(__file__))
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=sha(lib))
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
