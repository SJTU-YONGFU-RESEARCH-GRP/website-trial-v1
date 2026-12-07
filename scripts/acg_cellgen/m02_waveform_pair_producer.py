"""Publish a measured timing cell with its selected 36-event and twelve-state views."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_assertion_producer import produce as produce_timing
from m02_dff_complete_event_view import write_cell
from m02_dff_full_power_view import extend
from m02_ibex_finish_from_floorplan import checked
from m02_selected_dff_quiet_views import render
from m02_waveform_quiet_publication import native_quiet_records


def verified_clock_bounds(timing, binding):
    from m02_dff_clock_width_producer import replay
    proof = load(binding)
    require(load(proof['request']) == read(timing), 'Clock measurement belongs to a different timing request')
    with TemporaryDirectory() as tmp:
        replay(dict(read(timing), clockWidthEvidence=binding), Path(tmp))
    return proof['bounds']


def clocked_text(text, request, bounds):
    from m02_dff_clock_width_view import add_width
    for level, row in bounds.items():
        text = add_width(text, request, level, row['failPassPs'][1])
    return text


def sources(request):
    binding = request['fullEventLoadEvidence']
    proof = load(binding)
    require(proof.get('schemaVersion') == 'acg.m02-waveform-event-loads.v1', 'Different load proof format')
    timing = checked(proof['timingRequest'])
    parent = read(timing)
    if 'clockWidthEvidence' in proof:
        parent = dict(parent, clockWidthEvidence=proof['clockWidthEvidence'])
    require(request == dict(parent, fullEventLoadEvidence=binding,
                            selectedQuietEvidence=request['selectedQuietEvidence']), 'Different timing request')
    inventory = load(proof['inventory'])
    progress = load(inventory['progress'])
    identity = load(progress['inputs'])
    cell = proof['cells'][request['master']]
    require(inventory['measurementCount'] == len(cell['events']) == 36 and not progress['errors']
            and not progress['missing'] and set(cell['events']) == set(progress['measured'])
            and proof['qualification'] == identity['qualification'] and proof['waveformRequest'] == identity['cell']['request']
            and request['gds'] == identity['gds'] and request['extractedNetlist'] == identity['pex'],
            'Incomplete acquisition or different measured layout')
    replayed = {event:dict(eventEnergy=row['windows'],capacitance=row['charge'])
                for event,row in progress['measured'].items()}
    return timing, cell, dict(template=ref(timing),publication=cell['publication'],replayed=replayed)


def produce(request_file, output):
    request = read(request_file)
    timing, cell, row = sources(request)
    width = request.get('clockWidthEvidence')
    bounds = verified_clock_bounds(timing, width) if width else {}
    quiet = native_quiet_records(read(timing),request['selectedQuietEvidence'])
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        stage = work/'stage'
        produce_timing(timing,stage)
        lib = stage/'candidate.lib'
        require(ref(lib)['sha256']==cell['baseLiberty']['sha256'] and write_cell(request['master'],row,work)==cell,
                'Different rebuilt timing cell or measured loads')
        result, manifest = (read(stage/name) for name in ('result.json','manifest.json'))
        paired = stage/'paired'
        paired.mkdir()
        views, records = {}, {}
        for side in ('direct','independent'):
            source = work/cell['views'][side]['file']
            text,_,_,ledger = extend(source.read_text(),request,cell,side)
            states = {r['stateId']:(r['state'],quiet['selectedQuiet']['watts'][side][r['stateId']])
                      for r in quiet['leakage']['states']}
            target = paired/(side+'.lib')
            target.write_text(clocked_text(render(request,text,states), request, bounds))
            checked(dict(path=str(checked(request['fullEventLoadEvidence']).parent/side/'candidate.lib'),
                         sha256=ref(target)['sha256']))
            views[side] = dict(sha256=ref(target)['sha256'])
            records[side] = {key:r['joules'] for key,r in ledger.items()}
        lib.write_bytes((paired/'direct.lib').read_bytes())
        delta = {key:abs(a-records['independent'][key])/max(abs(a),abs(records['independent'][key]),1e-30)
                 for key,a in records['direct'].items()}
        require(len(delta)==36 and all(v<=.05 for v in delta.values()),'Event views disagree')
        binding = request['fullEventLoadEvidence']
        pair = dict(schemaVersion='acg.dff-event-power-comparison.v1',
            master=request['master'],requestSha256=ref(request_file)['sha256'],loadEvidenceSha256=binding['sha256'],
            selectedLibertySha256=ref(lib)['sha256'],eligibleForFlow=False,views=views,pathRecords=records,
            relativeDifferences=delta,selectedQuiet=quiet['selectedQuiet'])
        manifest['measurementSources'].update(selectedQuiet=request['selectedQuietEvidence'],fullEventLoadEvidence=binding)
        measurement=result['measurement']
        measurement.update(baselineLeakage=measurement['leakage'],**quiet,
            fullEventLoads=dict(source=binding,openstaPf=cell['views']['direct']['openstaPf']),
            pairedEventPower=dict(source=binding,events=36),selectedEventPower=dict(source=binding,events=36,path='direct'))
        if bounds:
            from m02_dff_clock_width_view import probe
            values = {level: row['openstaPs'] for level, row in bounds.items()}
            for side in views:
                for level, value in values.items():
                    require(probe(request, paired/(side+'.lib'), level, value, work) == value,
                            'Paired power Liberty clock constraint differs')
            measurement['clockWidths'] = dict(source=width, openstaPs=values)
            pair['clockWidths'] = measurement['clockWidths']
            manifest['measurementSources']['clockWidths'] = width
            result['records'] += len(values)
            manifest['recordCount'] = result['records']
        comparison = save(paired/'comparison.json', pair)
        manifest['pathComparison'] = dict(**views, comparison=dict(sha256=comparison['sha256']))
        result['producer']=manifest['producer']=ref(Path(__file__).resolve())
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(ref(lib),path=str(output/lib.name))
        saved=save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],result=dict(saved,path=str(output/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
