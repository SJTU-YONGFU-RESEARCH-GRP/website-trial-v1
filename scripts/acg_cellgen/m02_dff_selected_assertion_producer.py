"""Add a replayed asynchronous output arc after the selected DFF timing measurements."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import load, read, ref, save
from m02_async_output_arc import add_arc, measure, sta_assertion
from m02_dff_paired_width_producer import produce as produce_parent
from m02_ibex_finish_from_floorplan import checked
from m02_plan_dff_measurements import compatible
from m02_selected_assertion_timing import compare


def measurement(request, fixture):
    source=dict(request)
    report=load(source.pop('selectedAssertionEvidence'))
    row=report['cells'][source['master']]
    compatible(load(row['template']),source)
    require(report['withinFivePercent'] and row.get('selectedArcMissing') and
            'fullEventLoadEvidence' not in source, 'Expected an unpaired parent missing the assertion arc')
    extra=checked(row['supplemental']) if 'supplemental' in row else None
    replay=compare(checked(report['qualification']),fixture/'verification.json',
                   checked(report['acquisition']),source['asyncControl']['kind'],extra)
    actual=replay['cells'][source['master']]
    require(actual['withinFivePercent'] and actual['evidence']==row['evidence'] and
            actual['paths']==row['paths'] and actual['pulseEvidence']==source['extractedPulseEvidence']
            and all(actual['opensta'][k]==row['opensta'][k] for k in ('delayPs','slewPs')),
            'Selected independent assertion measurements differ')
    if extra:
        from m02_dff_wide_assertion_producer import measurement as wide
        return wide(dict(source,wideAssertionEvidence=ref(extra)))
    return measure(source)


def verify(request, library, stored, fixture):
    measured=measurement(request,fixture/'event')
    require(measured==stored['selectedAssertion'],'Selected assertion measurement differs')
    return sta_assertion(request,library,measured,fixture/'sta')


def produce(request_file,output):
    request=read(request_file)
    parent=dict(request)
    binding=parent.pop('selectedAssertionEvidence',None)
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        tmp=Path(tmp)
        stage=tmp/'stage'
        previous=request_file
        if binding:
            previous=tmp/'request.json'
            save(previous,parent)
        produce_parent(previous,stage)
        lib=stage/'candidate.lib'
        result=read(stage/'result.json')
        manifest=read(stage/'manifest.json')
        if binding:
            measured=measurement(request,tmp/'event')
            lib.write_text(add_arc(request,lib,measured))
            sta_assertion(request,lib,measured,tmp/'sta')
            result['measurement']['selectedAssertion']=measured
            result['records']+=2
            manifest['measurementSources']['selectedAssertion']=binding
        manifest['producer']=result['producer']=ref(Path(__file__).resolve())
        manifest['inputRequest']=result['request']=ref(request_file)
        result['liberty']=dict(ref(lib),path=str(output/'candidate.lib'))
        rr=save(stage/'result.json',result)
        manifest.update(recordCount=result['records'],outputs=dict(liberty=result['liberty'],
                        result=dict(rr,path=str(output/'result.json'))))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('input','output'):
        p.add_argument('--'+name,required=True,type=Path)
    args=p.parse_args()
    produce(args.input.resolve(),args.output.resolve())
