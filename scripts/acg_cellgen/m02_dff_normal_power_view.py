"""Render a verified 16-event normal-operation power view and read it in OpenSTA."""
import argparse
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from dff_producer import ref, require, verify
from m02_7t_dff_catalog import load, read
from m02_ibex_finish_from_floorplan import save
from m02_verify_dff_pex_events import collect
from sequential_ff_energy_allocation_v2 import allocate, analytical_power


def render(base,req,events,energies):
    require('internal_power' not in base and all(unit in base for unit in
            ['time_unit : "1ns"','voltage_unit : "1V"','current_unit : "1mA"','capacitive_load_unit (1, pf)']),
            'Unsupported power view or units')
    # OpenSTA resolves output switching voltage through the pg_pin's voltage_name.
    for rail,voltage in [('VDD',req['conditions']['vddV']),('VSS',0.0)]:
        name=req['pins'][rail]
        require(f'voltage_name : "{name}"' in base and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',name),'Unexpected rail identity')
        existing=re.findall(r'voltage_map\s*\(\s*'+re.escape(name)+r'\s*,\s*([-.+0-9Ee]+)\s*\)',base)
        if existing:
            require(len(existing)==1 and float(existing[0])==voltage,'Power rail voltage differs')
        else:
            marker='  cell ('+req['master']+') {'
            require(base.count(marker)==1,'Expected selected single-cell library')
            base=base.replace(marker,f'  voltage_map ({name},{voltage:.12g});\n'+marker)
    kind=req['asyncControl']['kind']
    role='S' if kind=='set' else 'R'
    pins={k:req['pins'][v] for k,v in [('D','D'),('Q','Q'),('C','CLK'),(role,'async')]}
    require(all(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',n) for n in [*pins.values(),req['master']]),
            'Unsupported pin or master name')
    a=allocate('rising_'+kind+'_dff',events,energies)
    groups={pin:[] for pin in ('C','D','Q')}
    for (location,signal,held),edges in a['groups'].items():
        lines=['      internal_power () {',f'        related_pg_pin : "{req["pins"]["VDD"]}";']
        when=' & '.join(('' if high else '!')+pins[k] for k,high in held)
        lines.append(f'        when : "{when}";')
        if location=='output':
            lines.append(f'        related_pin : "{pins[signal]}";')
        for edge,value in sorted(edges.items()):
            lines.append(f'        {edge}_power (scalar) {{ values ("{value["valueJ"]*1e12:.17g}"); }}')
        groups['Q' if location=='output' else signal].extend(lines+['      }'])
    for signal,lines in groups.items():
        marker='    pin ('+pins[signal]+') {'
        require(base.count(marker)==1,'Missing selected pin')
        base=base.replace(marker,marker+'\n'+'\n'.join(lines)+'\n    ')
    return base,a


def probe(lib,req,events,allocation,work):
    pins=req['pins']
    master=req['master']
    bench=work/'probe.v'
    bench.write_text('module top(input D,CLK,A, output Q); '+master+' x('+
                     ','.join('.'+pins[k]+'('+v+')' for k,v in [('D','D'),('CLK','CLK'),('async','A'),('Q','Q')])+'); endmodule\n')
    policy=load(req['timingEvidence'])['conditions']
    load_pf=policy['loadFarads']*1e12
    checks=[]
    for data,clock in [(.5,.5),(.3,.7)]:
        prob={}
        duties={'D':data,'C':clock,'Q':data}
        for e in events:
            prob[e['id']]=.5*math.prod(duties[k] if v else 1-duties[k]
                                        for k,v in e['before'].items() if k in duties and k!=e['input'])
        internal=analytical_power(allocation,2e6,1e6,prob)
        qdensity=.002*data*(1-data)
        switching=.5*policy['loadFarads']*req['conditions']['vddV']**2*qdensity*1e9
        script=work/f'probe-{data}.tcl'
        script.write_text('\n'.join(['read_liberty $::env(M02_POWER_LIB)','read_verilog probe.v','link_design top',
            f'set_load {load_pf} [get_ports Q]',f'set_input_transition {policy["fullRampSeconds"]*.6e9} [all_inputs]',
            f'set_power_activity -input_ports D -density .001 -duty {data}',
            f'set_power_activity -input_ports CLK -density .002 -duty {clock}',
            'set_power_activity -input_ports A -density 0 -duty 1',
            f'set_power_activity -pins x/Q -density {qdensity} -duty {data}',
            'report_power -instances x -digits 12','exit','']))
        log=work/f'probe-{data}.log'
        with log.open('w') as f:
            subprocess.run(['/usr/local/bin/sta','-threads','1','-no_init','-exit',script.name],cwd=work,
                           env=dict(os.environ,M02_POWER_LIB=str(lib)),stdout=f,stderr=subprocess.STDOUT,timeout=60,check=True)
        text=log.read_text()
        require(not re.search(r'\b(?:Error|Warning):',text),'OpenSTA diagnostic in '+str(log))
        row,=[r.split() for r in text.splitlines() if r.split()[-1:]==['x']]
        actual=list(map(float,row[:2]))
        require(all(math.isclose(x,y,rel_tol=2e-6,abs_tol=1e-18) for x,y in zip(actual,[internal,switching])),
                'OpenSTA internal/switching power differs from measured event allocation')
        checks.append(dict(dataDuty=data,clockDuty=clock,internalW=actual[0],switchingW=actual[1],
                           expectedInternalW=internal,expectedSwitchingW=switching,log=ref(log)))
    return checks


def build(publication,coverage,out):
    inventory=read(coverage)
    require(not inventory['missingNormalEventIndices'] and not inventory.get('failedEvents')
            and len(inventory['results'])==16,'Complete 16-event coverage required')
    rows=list(inventory['results'].values())
    for row in rows:
        verify(row['receipt'])
    replay=collect(publication,[Path(row['receipt']['path']).parent for row in rows])
    require(not replay['missingNormalEventIndices'] and replay['publication']==inventory['publication']
            and replay['platformLiberty']==inventory['platformLiberty']
            and all(replay['results'][int(k)]==v for k,v in inventory['results'].items()),'Publication or event values differ')
    req=read(publication/'request.json')
    events=[load(v['receipt'])['event'] for v in rows]
    energies={v['event']:v['energyJ'] for v in rows}
    verify(replay['platformLiberty'])
    from m02_dff_input_load import annotate, readback
    base,loads=annotate(Path(replay['platformLiberty']['path']).read_text(),req,[row['receipt'] for row in rows],['D','C'])
    body,allocation=render(base,req,events,energies)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage=Path(temp)/'view'
        stage.mkdir()
        lib=stage/'normal-power.lib'
        lib.write_text(body)
        input_loads=readback(lib,req['master'],loads)
        checks=probe(lib,req,events,allocation,stage)
        for item in checks:
            item['log']['path']=str(out/Path(item['log']['path']).name)
        save(stage/'verification.json',dict(coverage=ref(coverage),baseLiberty=replay['platformLiberty'],
             normalPowerLiberty=dict(ref(lib),path=str(out/lib.name)),opensta=checks,events=allocation['ledger'],
             inputLoadStates=loads,openstaInputLoadPf=input_loads,
             scope='Normal operation at the measured load, slew and PVT. Declared independent activity assumptions.'))
        if out.exists():
            require({p.name for p in out.iterdir()}=={p.name for p in stage.iterdir()},
                    'Existing power-view file inventory differs')
            for p in stage.iterdir():
                require(p.read_bytes()==(out/p.name).read_bytes(),'Existing power view differs: '+p.name)
        else:
            stage.rename(out)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('publication','coverage','output'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    build(args.publication.resolve(),args.coverage.resolve(),args.output.resolve())
