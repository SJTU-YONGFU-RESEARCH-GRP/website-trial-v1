"""Compare clock-to-Q delay and output slew in a selected DFF Liberty with extracted waveforms."""
import argparse
from pathlib import Path
import re

from cts_arc_domain_v1 import timing_groups
from dff_producer import crossings
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_dff_data_producer import data_proof
from support_role_resolver import attr, lib_groups


def check_clock(request, library):
    proof=data_proof(request)
    text=library.read_text()
    pins=request['pins']
    if attr(text,'time_unit')!='1ns' or any(float(attr(text,'slew_'+bound+'_threshold_pct_'+edge))!=pct
            for edge in ('rise','fall') for bound,pct in [('lower',20),('upper',80)]):
        raise ValueError('Unsupported Liberty time or slew units')
    cell=lib_groups(text,'cell')[request['master']]
    q=lib_groups(cell,'pin')[pins['Q']]
    timing,=[g for g in timing_groups(q) if attr(g,'related_pin')==pins['CLK'] and attr(g,'timing_type')=='rising_edge']
    rows={}
    for edge in ('rise','fall'):
        up=edge=='rise'
        measurements={}
        for arc in ('setup-'+edge, 'hold-'+('fall' if up else 'rise')):
            acquisition=load(proof[arc]['result'])
            offsets=sorted(acquisition.get('relaxedOffsetsPs',[1000,1500]))
            if len(offsets)!=2 or not 0<offsets[0]<offsets[1]:
                raise ValueError('Invalid relaxed clock baseline offsets')
            if arc=='setup-'+edge:
                baseline_key=f'{arc}/{offsets[-1]}'
            for offset in offsets:
                trial=acquisition['trials'][str(offset)]
                wave=checked(trial['waveform'])
                rows_v=[list(map(float,l.split())) for l in wave.read_text().splitlines()]
                after=[r for r in rows_v if r[0]>=7.6e-9]
                threshold=[.2,.5,.8] if up else [.8,.5,.2]
                times=[]
                for fraction in threshold:
                    t,=crossings(after,1,request['conditions']['vddV']*fraction,up)
                    if crossings(after,1,request['conditions']['vddV']*fraction,not up):
                        raise ValueError('Ambiguous clock-to-Q transition')
                    times.append(t)
                clock,=crossings(after,2,request['conditions']['vddV']/2,True)
                delay=times[1]-clock
                if not clock<=times[0]<times[1]<times[2] or abs(delay-trial['clockToQSeconds'])>0.15e-12:
                    raise ValueError('Clock reference or output transition differs')
                measurements[f'{arc}/{offset}']=dict(delayPs=delay*1e12,slewPs=(times[2]-times[0])*1e12,waveform=trial['waveform'])
        def selected_value(table):
            body=lib_groups(timing,table)['scalar']
            v,=re.findall(r'\bvalues\s*\(\s*"([-+.\deE]+)"\s*\)\s*;',body)
            return float(v)*1000
        baseline=measurements[baseline_key]
        for field in ('delayPs','slewPs'):
            if any(abs(baseline[field]-m[field])>5 for m in measurements.values()):
                raise ValueError('Wide setup and hold samples disagree by over 5 ps')
        rows[edge]=dict(observations=measurements,measuredDelayPs=baseline['delayPs'],measuredSlewPs=baseline['slewPs'],
                        selectedDelayPs=selected_value('cell_'+edge),selectedSlewPs=selected_value(edge+'_transition'))
    return dict(master=request['master'],library=ref(library),extractedNetlist=request['extractedNetlist'],arcs=rows)


def sta_clock_readback(request,library,measured,fixture):
    import os
    import subprocess
    from m02_read_dff_data_arcs import write_probe
    write_probe(request,fixture)
    conditions=load(request['timingEvidence'])['conditions']
    script=fixture/'clock-output.tcl'
    script.write_text("""read_liberty $::env(M02_LIB)
read_verilog probe.v
link_design probe
create_clock -name t -period 10 [get_ports CLK]
set_cmd_units -time ns -capacitance pF
set_clock_transition $::env(M02_SLEW_NS) [get_clocks t]
set_load $::env(M02_LOAD_PF) [get_ports Q]
set_case_analysis 1 [get_ports A]
set_output_delay -clock t 0 [get_ports Q]
foreach edge {rise fall} {
    puts "M02 clock-output $edge"
    report_checks -${edge}_to [get_ports Q] -fields {slew} -format full_clock -digits 6
}
exit
""")
    log=fixture/'clock-output.log'
    with log.open('w') as stream:
        subprocess.run(['sta','-no_init','-exit',script.name],cwd=fixture,env=dict(os.environ,M02_LIB=str(library.resolve()),
                       M02_LOAD_PF=str(conditions["loadFarads"]*1e12),M02_SLEW_NS=str(conditions["fullRampSeconds"]*0.6e9)),
                       stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=30)
    text=log.read_text()
    parts=re.split(r'^M02 clock-output (rise|fall)$',text,flags=re.M)
    if 'Error:' in text or parts[1::2]!=['rise','fall']:
        raise ValueError('Missing OpenSTA clock propagation paths')
    values={}
    for edge,report in zip(parts[1::2],parts[2::2]):
        marker=r'\^' if edge=='rise' else 'v'
        suffix='u/'+request['pins']['Q']+' ('+request['master']+')'
        row,=re.findall(r'^\s*([.\d]+)\s+([.\d]+)\s+[.\d]+\s+'+marker+r'\s+'+re.escape(suffix)+r'$',report,re.M)
        slew,delay=[float(v)*1000 for v in row]
        if ('Startpoint: u (rising edge-triggered flip-flop clocked by t)' not in report or
                'Endpoint: Q (output port clocked by t)' not in report or
                abs(slew-measured[edge]['measuredSlewPs'])>0.001 or abs(delay-measured[edge]['measuredDelayPs'])>0.001):
            raise ValueError('OpenSTA clock-to-Q or slew differs from waveform for '+edge)
        values[edge]=dict(delayPs=delay,slewPs=slew)
    return dict(picoseconds=values,log=ref(log))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('request','liberty','out'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    save(args.out,dict(request=ref(args.request.resolve()),**check_clock(read(args.request),args.liberty.resolve())))
