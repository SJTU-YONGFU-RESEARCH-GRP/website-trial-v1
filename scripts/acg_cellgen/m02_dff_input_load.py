"""Measure the inactive-control input load of a published DFF from eight events per pin."""
import argparse
import itertools
import math
from pathlib import Path
import re
import subprocess
import tempfile

from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_dff_pex_events import collect
from support_role_resolver import lib_groups


def annotate(text, req, pairs, roles):
    if 'capacitive_load_unit (1, pf)' not in text:
        raise ValueError('Unsupported capacitance unit')
    pins = lib_groups(lib_groups(text,'cell')[req['master']],'pin')
    control = 'R' if req['asyncControl']['kind']=='reset' else 'S'
    loads = {}
    for role in roles:
        pin = req['pins']['CLK' if role=='C' else 'D']
        if re.search(r'\b(?:rise_|fall_)?capacitance\s*:',pins[pin]):
            raise ValueError('Input pin already has a load declaration')
        states = {}
        for item in pairs:
            pair = load(item)
            event = pair['event']
            if event['input']!=role:
                continue
            before = event['before']
            key = tuple(before[k] for k in ('D','C','Q'))
            if before[control]!=1 or key in states:
                raise ValueError('Unexpected asynchronous control or duplicate input state')
            values = [pair['results'][name]['measurement']['effectiveCapacitanceF'] for name in ('direct','independent')]
            if not all(math.isfinite(v) and v>0 for v in values) or abs(values[0]-values[1])/max(values)>.05:
                raise ValueError('Input capacitance paths disagree')
            states[key] = dict(event=event['id'],comparison=item,directF=values[0],independentF=values[1])
        if set(states)!=set(itertools.product((0,1),repeat=3)):
            raise ValueError('Eight measured states required for '+pin)
        maximum = max(v['directF'] for v in states.values())*1e12
        marker='    pin ('+pin+') {'
        if text.count(marker)!=1:
            raise ValueError('Missing unique input pin')
        text=text.replace(marker,marker+f'\n      capacitance : {maximum:.17g};')
        loads[pin]=dict(maximumPf=maximum,states=list(states.values()))
    return text,loads


def readback(lib, master, loads):
    commands=['read_liberty {'+str(lib)+'}', 'set_cmd_units -capacitance pF']
    for pin in loads:
        commands.extend(['set p [get_lib_pins {'+master+'/'+pin+'}]',
            'if {[llength $p] != 1} {exit 1}',
            'puts "M02_PIN '+pin+' [get_property [lindex $p 0] direction] [sta::capacitance_sta_ui [[lindex $p 0] capacitance [sta::cmd_scene] max]]"'])
    run=subprocess.run(['sta','-no_init','-no_splash','-exit','/dev/stdin'],input='\n'.join(commands+['exit 0','']),
                       text=True,capture_output=True,timeout=20,check=True)
    if re.search(r'\b(?:Warning|Error):',run.stderr+run.stdout):
        raise ValueError('OpenSTA diagnostic: '+run.stderr+run.stdout)
    actual={}
    for line in run.stdout.splitlines():
        if line.startswith('M02_PIN '):
            _,pin,direction,value=line.split()
            if direction.lower()!='input' or pin in actual:
                raise ValueError('Ambiguous Liberty input')
            actual[pin]=float(value)
    if set(actual)!=set(loads) or any(not math.isclose(actual[p],v['maximumPf'],rel_tol=1e-5) for p,v in loads.items()):
        raise ValueError('OpenSTA input load differs: '+str(actual))
    return actual


def verify_extension(previous, successor):
    if not successor:
        raise ValueError('Cannot remove published pin load evidence')
    before,after=load(previous),load(successor)
    if (before['publication']!=after['publication'] or before['baseLiberty']!=after['baseLiberty'] or
            not set(before['pins']) < set(after['pins']) or
            any(after['pins'][pin]!=states for pin,states in before['pins'].items())):
        raise ValueError('A load extension must retain every published event and add a measured pin')


def build(publication,coverage,roles,out):
    req=read(publication/'request.json')
    inventory=read(coverage)
    pairs=[row['receipt'] for row in inventory['results'].values() if load(row['receipt'])['event']['input'] in roles]
    replay=collect(publication,[checked(pair).parent for pair in pairs])
    if inventory['publication']!=replay['publication'] or inventory['platformLiberty']!=replay['platformLiberty']:
        raise ValueError('Coverage belongs to another publication')
    text,loads=annotate(checked(replay['platformLiberty']).read_text(),req,pairs,roles)
    out.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage=Path(temp)/'load'
        stage.mkdir()
        lib=stage/'input-load.lib'
        lib.write_text(text)
        actual=readback(lib,req['master'],loads)
        save(stage/'readback.json',dict(publication=replay['publication'],baseLiberty=replay['platformLiberty'],
             view=dict(ref(lib),path=str(out/lib.name)),pins=loads,openstaPf=actual,
             scope='Maximum direct-path capacitance across eight normal-operation states at the measured PVT and slew'))
        if out.exists():
            if any(not (out/p.name).is_file() or p.read_bytes()!=(out/p.name).read_bytes() for p in stage.iterdir()):
                raise ValueError('Existing input-load output differs')
        else:
            stage.rename(out)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('publication','coverage','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--pin',action='append',choices=('D','CLK'),required=True)
    args=parser.parse_args()
    roles=list(dict.fromkeys('C' if pin=='CLK' else pin for pin in args.pin))
    build(args.publication.resolve(),args.coverage.resolve(),roles,args.output.resolve())
