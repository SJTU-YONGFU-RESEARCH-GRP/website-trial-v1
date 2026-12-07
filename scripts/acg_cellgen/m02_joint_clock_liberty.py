"""Create a measured correction to one clock constraint in the selected full Liberty."""
import argparse
import re
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read,load,ref
from m02_ibex_finish_from_floorplan import checked,save
from m02_dff_clock_width_view import probe
from m02_verify_joint_clock_width import verify
from repair_resize_semantics_v1 import library_cells
from support_role_resolver import attr,lib_groups


def corrected(text,request,level,old_ps,new_ps):
    require(new_ps>old_ps,'Joint clock limit must cover both capture directions')
    return replace_clock_width(text,request,level,old_ps,new_ps)


def replace_clock_width(text,request,level,old_ps,new_ps):
    require(level in ('high','low') and min(old_ps,new_ps)>0 and attr(text,'time_unit')=='1ns','Invalid clock correction')
    cell=library_cells(text)[request['master']]
    pin=lib_groups(cell,'pin')[request['pins']['CLK']]
    name='min_pulse_width_'+level
    old=attr(pin,name)
    require(Decimal(old)*1000==Decimal(str(old_ps)) and cell.count(pin)==text.count(cell)==1,
            'Selected source clock limit differs')
    changed,count=re.subn(r'(\b'+name+r'\s*:\s*)'+re.escape(old)+r'(\s*;)',
                          lambda m:m[1]+format(new_ps/1000,'.12g')+m[2],pin)
    require(count==1,'Ambiguous clock limit')
    return text.replace(cell,cell.replace(pin,changed))


def build(release,screen,proof_file,destination,acquisition=None):
    verify(release,screen,proof_file.parent,300)
    proof=read(proof_file)
    require(proof_file.name=='joint-width.json' and proof['passed'],'Missing verified joint width')
    request=load(read(screen)['inputs']['request'])
    selected=load(proof['selected'])
    library=checked(selected['liberty'])
    level=proof['level']
    original_values=selected['cells'][request['master']]['openstaPs']
    values=dict(original_values)
    values[level]=proof['testedWidthPs']
    destination.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage=Path(tmp)/'view'
        stage.mkdir()
        output=stage/'candidate.lib'
        output.write_text(corrected(library.read_text(),request,level,original_values[level],values[level]))
        probes={}
        for label,source,expected in [('prior',library,original_values),('corrected',output,values)]:
            folder=stage/label
            folder.mkdir()
            probes[label]={k:probe(request,source,k,v,folder) for k,v in expected.items()}
        binding=dict(ref(output),path=str(destination/output.name))
        result=dict(source=selected['liberty'],measurement=ref(proof_file),candidate=selected['candidate'],
                    master=request['master'],liberty=binding,openstaPs=probes,scope=proof['scope'])
        if acquisition is not None:
            from m02_release_dff_event_pair import acquisition_proof
            from m02_dff_full_power_view import extend, control_power, probe as probe_power
            complete=acquisition_proof(release,acquisition)
            loads=read(complete)
            master=request['master']
            record=read(acquisition/'power'/master/'verification.json')
            cell=loads['cells'][master]
            require(load(loads['plan'])['cells'][master]['template']==read(screen)['inputs']['request'],
                    'Event-power measurements use a different source')
            views={}
            for side,parent in record['views'].items():
                base=complete.parent/(master+'-'+side+'.lib')
                require(ref(base)['sha256']==cell['views'][side]['sha256'],'Event load view changed')
                text,normal,allocation,events=extend(base.read_text(),request,cell,side)
                require(checked(parent['liberty']).read_text()==text and len(events)==36,
                        'Measured event library differs')
                folder=stage/side
                folder.mkdir()
                lib=folder/'candidate.lib'
                lib.write_text(corrected(text,request,level,original_values[level],values[level]))
                powers=probe_power(lib,request,normal,allocation,folder)+control_power(lib,request,cell,side,folder)
                for power in powers:
                    path=checked(power['log'])
                    power['log']['path']=str(destination/side/path.name)
                views[side]=dict(liberty=dict(ref(lib),path=str(destination/side/lib.name)),events=len(events),
                                 powerChecks=powers,source=parent['liberty'],
                                 openstaPs={k:probe(request,lib,k,v,folder) for k,v in values.items()})
            result.update(acquisition=ref(acquisition/'verification.json'),powerViews=views)
        save(stage/'readback.json',result)
        if destination.exists():
            require(result==read(destination/'readback.json') and checked(binding).read_bytes()==output.read_bytes(),
                    'Existing corrected library differs')
            for view in result.get('powerViews',{}).values():
                checked(view['liberty'])
                for record in view['powerChecks']:
                    checked(record['log'])
        else:
            stage.rename(destination)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('release','screen','proof','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--acquisition',type=Path,help='Also export and verify the paired event-power views')
    args=parser.parse_args()
    build(*(p.resolve() for p in (args.release,args.screen,args.proof,args.output)),acquisition=args.acquisition.resolve() if args.acquisition else None)
