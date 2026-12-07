"""Publish the verified direct event-power view as the selected DFF Liberty."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from char_bridge import groups
from measured_characterization_v1 import check_library_context
from support_role_resolver import lib_groups
from dff_producer import require
from m02_7t_dff_catalog import load, read, ref, save
from m02_archive_library_views import tokens
from m02_dff_full_power_view import extend
from m02_dff_paired_width_producer import produce as produce_parent
from m02_read_selected_dff_events import table_values


def without_event_tables(text):
    for args,body in groups(text,'internal_power'):
        block='internal_power () {'+body+'}'
        require(not args and block in text,'Unexpected internal power group')
        text=text.replace(block,'',1)
    return tokens(text)


def promote(request, stage, manifest, result):
    selected=stage/'candidate.lib'
    direct=stage/'paired/direct.lib'
    comparison_file=stage/'paired/comparison.json'
    pair=read(comparison_file)
    source=request['fullEventLoadEvidence']
    original=selected.read_text()
    measured=direct.read_text()
    check_library_context(original,measured)
    def cell_body(text):
        return lib_groups(text,'cell')[request['master']]
    require(pair['eligibleForFlow'] is False and pair['master']==request['master']
            and pair['loadEvidenceSha256']==source['sha256'] and pair['requestSha256']==result['request']['sha256']
            and pair['views']['direct']['sha256']==ref(direct)['sha256']
            and pair['selectedLibertySha256']==ref(selected)['sha256']
            and manifest['pathComparison']['comparison']['sha256']==ref(comparison_file)['sha256']
            and without_event_tables(cell_body(original))==without_event_tables(cell_body(measured)),
            'Power promotion changed a non-power field or used a different publication')
    cell=load(source)['cells'][request['master']]
    rebuilt,_,_,ledger=extend(original,request,cell,'direct')
    require(len(ledger)==36 and pair['pathRecords']['direct']=={k:v['joules'] for k,v in ledger.items()}
            and table_values(rebuilt,request,paired=False)==table_values(measured,request,paired=False),
            'Measured power attachment differs from the complete event domain')
    selected.write_text(original.replace(cell_body(original),cell_body(measured),1))
    pair['selectedLibertySha256']=ref(selected)['sha256']
    manifest['pathComparison']['comparison']=dict(sha256=save(comparison_file,pair)['sha256'])
    result['measurement']['selectedEventPower']=dict(source=source,events=len(ledger),path='direct')


def produce(request_file, output):
    require(not output.exists(),'Producer destination exists')
    output.parent.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage=Path(tmp)/'stage'
        produce_parent(request_file,stage)
        manifest=read(stage/'manifest.json')
        result=read(stage/'result.json')
        if 'pairedEventPower' in result['measurement']:
            promote(read(request_file),stage,manifest,result)
        manifest['producer']=result['producer']=ref(Path(__file__).resolve())
        result['liberty']=dict(path=str(output/'candidate.lib'),sha256=ref(stage/'candidate.lib')['sha256'])
        rr=save(stage/'result.json',result)
        manifest['outputs']=dict(liberty=result['liberty'],result=dict(rr,path=str(output/'result.json')))
        save(stage/'manifest.json',manifest)
        stage.rename(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('input','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    produce(args.input.resolve(),args.output.resolve())
