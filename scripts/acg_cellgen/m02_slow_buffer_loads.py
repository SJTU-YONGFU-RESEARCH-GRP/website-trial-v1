"""Resolve slew violations on a replayed CTS checkpoint into clock/data and wire/pin loads."""
import argparse
import os
import statistics
import subprocess
from collections import Counter
from pathlib import Path

from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save

TRACE = """read_liberty $::env(PROBE_LIB)
read_db -hier $::env(PROBE_DB)
read_sdc $::env(PROBE_SDC)
source $::env(PROBE_RC)
set_propagated_clock [all_clocks]
estimate_parasitics -placement
set scene [sta::cmd_scene]
set in [open $::env(PROBE_PINS) r]
set out [open $::env(PROBE_LOADS) w]
while {[gets $in name] >= 0} {
    set pin [get_pins -quiet [list $name]]
    if {[llength $pin] != 1 || ![$pin is_driver]} {error "invalid driver $name"}
    set net [$pin net]
    set count 0
    foreach other [sta::net_connected_pins_sorted $net] {
        if {[$other is_load]} {incr count}
    }
    puts $out [join [list $name [get_full_name $net] [sta::is_clock $pin] $count [$net pin_capacitance $scene max] [$net wire_capacitance $scene max]] "\t"]
}
close $in
close $out
"""


def run(comparison, out):
    data = read(comparison)
    native = read(checked(data['probe']))
    branch = data['branches']['expanded']
    report = checked(branch['slew'])
    pins = {}
    for line in report.read_text().splitlines():
        if '(VIOLATED)' in line:
            name,limit,slew,slack,status = line.split()
            if name in pins or status != '(VIOLATED)' or float(slack)>=0 or float(slew)<=float(limit):
                raise ValueError('Invalid slew report row')
            pins[name] = float(slew)
    if not pins or len(pins)!=branch['slewViolations']:
        raise ValueError('Slew count differs from receipt')
    out.mkdir(exist_ok=True,parents=True)
    script, selected, result, log = (out/name for name in ('loads.tcl','pins.txt','loads.tsv','openroad.log'))
    script.write_text(TRACE)
    selected.write_text('\n'.join(pins)+'\n')
    with log.open('w') as stream:
        subprocess.run([str(checked(native['simulator'])),'-no_init','-exit','-threads','1',str(script)],
                       stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=180,
                       env=dict(os.environ,PROBE_LIB=str(checked(branch['library'])),PROBE_DB=str(checked(native['db'])),
                                PROBE_SDC=str(checked(native['sdc'])),PROBE_RC=str(checked(native['rc'])),
                                PROBE_PINS=str(selected),PROBE_LOADS=str(result)))
    rows = {}
    for line in result.read_text().splitlines():
        name,net,clock,fanout,pc,wc = line.split('\t')
        sinks,cell,wire = int(fanout),float(pc)*1e15,float(wc)*1e15
        if name not in pins or name in rows or clock not in ('0','1') or sinks<1 or min(cell,wire)<0 or not cell+wire>0:
            raise ValueError('Invalid driver load')
        rows[name] = dict(net=net,clock=clock=='1',sinks=sinks,pinFf=cell,wireFf=wire,slewNs=pins[name])
    if rows.keys()!=pins.keys():
        raise ValueError('Missing driver analysis')
    summary = {}
    for label, clock in [('clock',True),('data',False)]:
        group = {k:v for k,v in rows.items() if v['clock']==clock}
        summary[label] = dict(count=len(group),fanouts=dict(Counter(r['sinks'] for r in group.values())),
                              wireDominated=sum(r['wireFf']>r['pinFf'] for r in group.values()))
        if group:
            worst = max(group,key=lambda k:group[k]['slewNs'])
            summary[label].update(worst=dict(pin=worst,**group[worst]),
                                  medianWireFf=statistics.median(r['wireFf'] for r in group.values()),
                                  medianPinFf=statistics.median(r['pinFf'] for r in group.values()))
    save(out/'summary.json',dict(comparison=ref(comparison),native=data['probe'],report=ref(report),trace=ref(script),
                                 loads=ref(result),log=ref(log),groups=summary))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('comparison',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    run(args.comparison.resolve(),args.output.resolve())
