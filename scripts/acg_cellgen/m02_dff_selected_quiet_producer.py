"""Extend a selected, published DFF with twelve waveform-backed leakage states."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref, save
from m02_dff_paired_power_producer import produce as produce_parent
from m02_selected_dff_quiet_views import measured_rows, render, require, selected_tables
from m02_ibex_finish_from_floorplan import checked


def sources(request):
    binding=request['selectedQuietEvidence']
    measured=load(binding)
    identity=load(measured['inputs'])
    role=request['function']
    source=identity['cells'][role]
    qual=load(identity['qualification'])
    master=request['master']
    parent=load(source['request'])
    require(parent=={k:v for k,v in request.items() if k!='selectedQuietEvidence'}
            and source['master']==master and qual['candidate']==identity['candidate'],
            'Quiet-state measurements belong to another selected DFF')
    release=load(qual['releaseReadback'])
    require(release['cells'][master]['template']==source['request'],'Different released DFF request')
    selected=qual['missingTreatmentMeasurements'][master]
    assembly=load(load(qual['library'])['preparation']['assembly']['manifest'])
    cell,=[c for c in assembly['selection']['cells'] if c['masterName']==master]
    require(selected['measurement']==cell['evidence']['characterization']
            and selected['pathComparison']==cell['evidence']['pathComparison']==source['comparison'],
            'Different published measurement or comparison')
    stored=load(selected['measurement'])
    manifest=load(stored['manifest'])
    require(load(stored['request'])==parent and stored['pairedViews'] is True
            and manifest['outputs']['liberty']['sha256']==cell['liberty']['sha256'],
            'Published DFF differs from measurement source')
    rows={side:measured_rows(parent,measured['cells'][role],stimulus)
          for side,stimulus in [('direct','direct'),('independent','alternate')]}
    for key,(_,a) in rows['direct'].items():
        b=rows['independent'][key][1]
        require(abs(a-b)<=.05*max(a,b),'Quiet preparations disagree')
    return cell,manifest,rows


def produce(request_file,output):
    request=read(request_file)
    if 'selectedQuietEvidence' not in request:
        output.parent.mkdir(parents=True,exist_ok=True)
        require(not output.exists(),'Producer destination exists')
        with TemporaryDirectory(dir=output.parent) as temp:
            stage=Path(temp)/'stage'
            produce_parent(request_file,stage)
            result=read(stage/'result.json')
            manifest=read(stage/'manifest.json')
            manifest['producer']=result['producer']=ref(Path(__file__).resolve())
            result['liberty']=dict(path=str(output/'candidate.lib'),sha256=ref(stage/'candidate.lib')['sha256'])
            digest=save(stage/'result.json',result)['sha256']
            manifest['outputs']=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=digest))
            save(stage/'manifest.json',manifest)
            stage.rename(output)
        return
    cell,manifest,rows=sources(request)
    result=load(manifest['outputs']['result'])
    pair=load(cell['evidence']['pathComparison'])
    require(result['accepted'] and pair['requestSha256']==result['request']['sha256']
            and pair['selectedLibertySha256']==cell['liberty']['sha256']
            and pair['loadEvidenceSha256']==request['fullEventLoadEvidence']['sha256'],
            'Paired view belongs to another parent')
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        (stage/'paired').mkdir(parents=True)
        for side,role in [('selected','liberty'),('direct','directLiberty'),('independent','independentLiberty')]:
            original=cell[role] if side=='selected' else cell['evidence'][role]
            target=stage/'candidate.lib' if side=='selected' else stage/'paired'/(side+'.lib')
            if side!='selected':
                require(original['sha256']==pair['views'][side]['sha256'],'Different parent power view')
            states=rows['independent' if side=='independent' else 'direct']
            target.write_text(render(request,checked(original).read_text(),states))
            selected_tables(request,target,{k:w for k,(_,w) in states.items()})
            if side!='selected':
                pair['views'][side]=dict(sha256=ref(target)['sha256'])
        binding=request['selectedQuietEvidence']
        readings={side:{k:w for k,(_,w) in states.items()} for side,states in rows.items()}
        record=dict(source=binding,watts=readings)
        pair.update(requestSha256=ref(request_file)['sha256'],selectedLibertySha256=ref(stage/'candidate.lib')['sha256'],
                    selectedQuiet=record)
        comparison=save(stage/'paired/comparison.json',pair)
        manifest['pathComparison']=dict(**pair['views'],comparison=dict(sha256=comparison['sha256']))
        result['measurement']['selectedQuiet']=record
        result['measurement']['baselineLeakage']=result['measurement']['leakage']
        result['measurement']['leakage']=dict(schemaVersion='acg.dff-selected-quiet-states.v1',
            evidence=binding,method='Integrated steady-state ngspice supply current',
            policy='Maximum measured direct leakage across all twelve legal states',
            cellLeakagePowerWatts=max(readings['direct'].values()),
            states=[dict(stateId=k,state=state,leakageWatts=w) for k,(state,w) in rows['direct'].items()])
        manifest['measurementSources']['selectedQuiet']=binding
        result['producer']=manifest['producer']=ref(Path(__file__).resolve())
        result['request']=manifest['inputRequest']=ref(request_file)
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=pair['selectedLibertySha256'])
        rr=save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],result=dict(path=str(output/'result.json'),sha256=rr['sha256']))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


def verify_outputs(request_file,folder):
    with TemporaryDirectory() as temp:
        restored=Path(temp)/'producer'
        produce(request_file,restored)
        for name in ('candidate.lib','paired/direct.lib','paired/independent.lib','paired/comparison.json'):
            require((restored/name).read_bytes()==(folder/name).read_bytes(),'Different quiet-state product '+name)
        for name in ('result.json','manifest.json'):
            expected=read(restored/name)
            actual=read(folder/name)
            if name=='result.json':
                expected['liberty']['path']=str(folder/'candidate.lib')
            else:
                expected['outputs']=dict(liberty=ref(folder/'candidate.lib'),result=ref(folder/'result.json'))
            require(expected==actual,'Different quiet-state publication '+name)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('input','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
