"""Build the asynchronous assertion-to-Q Liberty arc from retained PEX pulse trials."""
import argparse
import os
import re
import subprocess
from pathlib import Path

from cts_arc_domain_v1 import timing_groups
from dff_producer import crossings, require
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import save
from m02_verify_async_pulse import verify_sweep
from m02_read_dff_data_arcs import write_probe
from support_role_resolver import attr, lib_groups


def measure(request, extra_trial=None):
    binding=request['extractedPulseEvidence']
    sweep=load(binding)
    original=load(sweep['request'])
    require(all(request.get(k)==v for k,v in original.items()), 'Pulse request differs from selected cell')
    policy=verify_sweep(original,binding)
    up=request['asyncControl']['kind']=='set'
    supply=request['conditions']['vddV']
    observations=[]
    trials=[(812,sweep['trials']['812']),(1600,sweep['trials']['1600'])]
    if extra_trial is not None:
        from m02_verify_async_pulse import replay
        from m02_pulse_recapture import classify_recapture
        require(extra_trial['sweep']==binding and extra_trial['widthPs']==1200,
                'Supplemental assertion trial has a different source or width')
        trial=extra_trial['trial']
        replay(original,policy['loadFf'],1200,trial,classify_recapture)
        trials[0]=(1200,trial)
    for width,trial in trials:
        require(trial['state']=='retained-and-recaptured','Wide assertion did not capture')
        rows=[list(map(float,line.split())) for line in Path(trial['waveform']['path']).read_text().splitlines()]
        window=[row for row in rows if 5.98e-9<=row[0]<(5.99+width/1000)*1e-9]
        require(all(row[2]<0.2*supply for row in window),'Clock active during assertion')
        assertion,=crossings(window,3,supply/2,False)
        times=[]
        for fraction in ((.2,.5,.8) if up else (.8,.5,.2)):
            threshold=fraction*supply
            crossing,=crossings(window,1,threshold,up)
            require(not crossings(window,1,threshold,not up),'Ambiguous asserted response')
            times.append(crossing)
        require(assertion<times[0]<times[1]<times[2],'Output must settle before control release')
        observations.append(dict(widthPs=width,delayPs=(times[1]-assertion)*1e12,
                                 slewPs=(times[2]-times[0])*1e12,waveform=trial['waveform']))
    selected=observations[-1]
    require(all(abs(selected[k]-observations[0][k])<=1 for k in ('delayPs','slewPs')),
            'Independent wide pulse durations disagree')
    return dict(relatedPin=request['pins']['async'],edge='rise' if up else 'fall',
                timingType='preset' if up else 'clear',sense='negative_unate' if up else 'positive_unate',
                delayPs=selected['delayPs'],slewPs=selected['slewPs'],observations=observations,
                loadFf=policy['loadFf'],slew20to80Ps=policy['slew20to80Ps'],condition=policy['condition'])


def add_arc(request,library,measurement):
    text=library.read_text()
    require(attr(text,'time_unit')=='1ns' and all(
        float(attr(text,f'slew_{bound}_threshold_pct_{edge}'))==threshold for edge in ('rise','fall')
        for bound,threshold in [('lower',20),('upper',80)]),'Unexpected units or thresholds')
    cell=lib_groups(text,'cell')[request['master']]
    q=lib_groups(cell,'pin')[request['pins']['Q']]
    require(not any(attr(g,'related_pin')==measurement['relatedPin'] for g in timing_groups(q)),
            'Existing asynchronous output arc needs review')
    edge=measurement['edge']
    group=('    timing () {\n'
           f'      related_pin : "{measurement["relatedPin"]}";\n'
           f'      timing_type : {measurement["timingType"]};\n'
           f'      timing_sense : {measurement["sense"]};\n'
           f'      cell_{edge} (scalar) {{ values ("{measurement["delayPs"]/1000:.15g}"); }}\n'
           f'      {edge}_transition (scalar) {{ values ("{measurement["slewPs"]/1000:.15g}"); }}\n'
           '    }\n')
    require(text.count(cell)==1 and cell.count(q)==1,'Ambiguous output pin')
    return text.replace(cell,cell.replace(q,q+'\n'+group))


def sta_assertion(request,library,measurement,fixture):
    write_probe(request,fixture)
    script=fixture/'assertion.tcl'
    script.write_text("""read_liberty $::env(M02_LIB)
read_verilog probe.v
link_design probe
set sta_preset_clear_arcs_enabled 1
set_cmd_units -time ns -capacitance pF
create_clock -name t -period 10
set_input_delay -clock t 0 [get_ports A]
set_input_transition $::env(M02_SLEW) [get_ports A]
set_load $::env(M02_LOAD) [get_ports Q]
set_output_delay -clock t 0 [get_ports Q]
report_checks -from [get_ports A] -to [get_ports Q] -fields {slew} -digits 6
exit
""")
    env=dict(os.environ,M02_LIB=str(library.resolve()),M02_SLEW=str(measurement['slew20to80Ps']/1000),
             M02_LOAD=str(measurement['loadFf']/1000))
    proc=subprocess.run(['sta','-no_init','-exit',script.name],cwd=fixture,env=env,stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,text=True,check=True,timeout=30)
    log=fixture/'assertion.log'
    log.write_text(proc.stdout)
    marker='v' if measurement['edge']=='fall' else r'\^'
    which=re.escape(f"u/{request['pins']['Q']} ({request['master']})")
    rows=re.findall(r'^\s*([.\d]+)\s+([.\d]+)\s+[.\d]+\s+'+marker+r'\s+'+which+'$',proc.stdout,re.M)
    require('Error:' not in proc.stdout and 'Startpoint: A (input port clocked by t)' in proc.stdout
            and re.search(r' v A \(in\)$',proc.stdout,re.M) and len(rows)==1,'Missing async assertion path')
    slew,delay=[float(v)*1000 for v in rows[0]]
    require(abs(delay-measurement['delayPs'])<=0.001 and abs(slew-measurement['slewPs'])<=0.001,
            'Async output path differs from PEX waveforms')
    return dict(log=ref(log.resolve()),delayPs=delay,slewPs=slew)


def verify_assertion(request,library,stored,fixture):
    require(request['extractedAssertionEvidence']==request['extractedPulseEvidence'],'Different assertion sweep')
    observed=measure(request)
    require(stored.get('extractedAssertion')==observed,'Stored assertion measurement differs from PEX')
    return sta_assertion(request,library,observed,fixture)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('request','library','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    req=read(args.request)
    measurement=measure(req)
    updated=add_arc(req,args.library,measurement)
    args.output.mkdir(parents=True,exist_ok=False)
    library=args.output/'candidate.lib'
    library.write_text(updated)
    save(args.output/'assertion.json',dict(request=ref(args.request.resolve()),input=ref(args.library.resolve()),
         liberty=ref(library.resolve()),measurement=measurement,
         opensta=sta_assertion(req,library,measurement,args.output/'sta')))
