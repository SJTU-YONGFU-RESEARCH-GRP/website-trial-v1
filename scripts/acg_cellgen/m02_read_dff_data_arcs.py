"""Read signed setup and hold values for both D transitions from an actual Liberty with OpenSTA."""
import os
from pathlib import Path
import re
import subprocess

from m02_7t_dff_catalog import load, ref
from m02_ibex_finish_from_floorplan import checked, save

PROBE = """read_liberty $::env(M02_STA_LIBERTY)
read_verilog probe.v
link_design probe
create_clock -name t -period 10 [get_ports CLK]
set_case_analysis 1 [get_ports A]
set_input_delay -clock t 1 [get_ports D]
foreach {kind mode} {setup max hold min} {
    foreach edge {rise fall} {
        puts "M02 $kind $edge"
        report_checks -from [get_ports D] -${edge}_to [get_pins u/$::env(M02_STA_DATA)] -path_delay $mode -format full_clock -digits 6
    }
}
exit
"""


def write_probe(request, out):
    pins=request['pins']
    identifiers=[request['master'], *(pins[k] for k in ('CLK','D','async','Q'))]
    if not all(re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',s) for s in identifiers) or request['asyncControl']['activeLevel']!='low':
        raise ValueError('Unsupported probe pin or control')
    out.mkdir(exist_ok=True,parents=True)
    ports=','.join(f'.{pins[k]}({port})' for k,port in [('CLK','CLK'),('D','D'),('async','A'),('Q','Q')])
    (out/'probe.v').write_text(f"module probe(input CLK,D,A,output Q);\n{request['master']} u({ports});\nendmodule\n")


def read_arcs(request, library, out):
    write_probe(request, out)
    pins=request['pins']
    (out/'probe.tcl').write_text(PROBE)
    log=out/'opensta.log'
    with log.open('w') as stream:
        subprocess.run(['sta','-no_init','-exit','probe.tcl'],cwd=out,
            env=dict(os.environ,M02_STA_DATA=pins['D'],M02_STA_LIBERTY=str(library.resolve())),
            stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=30)
    return parse_arcs(request,log)


def parse_arcs(request,log):
    pins=request['pins']
    text=log.read_text()
    if 'Error:' in text:
        raise ValueError('OpenSTA failed to read data arcs')
    parts=re.split(r'^M02 (setup|hold) (rise|fall)\s*$',text,flags=re.M)[1:]
    values={}
    for kind,edge,report in zip(parts[::3],parts[1::3],parts[2::3]):
        delta,=re.findall(r'^\s*([-+.\d]+)\s+[-+.\d]+\s+library '+kind+r' time\s*$',report,re.M)
        pin='u/'+pins['D']+' ('+request['master']+')'
        marker=r'\^' if edge=='rise' else 'v'
        if not re.search(marker+r'\s+'+re.escape(pin),report) or 'Startpoint: D ' not in report or 'Endpoint: u ' not in report:
            raise ValueError('Unexpected setup/hold endpoints')
        values[f'{kind}-{edge}']=float(delta)*(-1000 if kind=='setup' else 1000)
    if set(values)!={k+'-'+d for k in ('setup','hold') for d in ('rise','fall')}:
        raise ValueError('Four measured data arcs required')
    return dict(master=request['master'],picoseconds=values,log=ref(log))


def verify_data_readback(request, stored, observed):
    if 'releaseStateEvidence' in request:
        from m02_release_state_binding import resolve
        request,_ = resolve(request,stored)
    if 'clockStateEvidence' in request:
        from m02_clock_state_binding import parent_request
        request = parent_request(request,stored)
    if 'asyncStateEvidence' in request:
        from m02_async_state_liberty import effective_pulse
        effective_pulse(request,stored)
        request = {k:v for k,v in request.items() if k != 'asyncStateEvidence'}
    if 'stateDataEvidence' in request or 'stateData' in stored:
        binding = request.get('stateDataEvidence')
        if not binding:
            raise ValueError('State data requires a measured request')
        manifest = load(binding)
        bounds = manifest['boundsPs']
        parent = {k:v for k,v in request.items() if k != 'stateDataEvidence'}
        if (load(manifest['request']) != parent or manifest['master'] != request['master']
                or stored.get('stateData') != dict(source=binding, boundsPs=bounds)
                or observed != parse_arcs(request, checked(observed['log']))):
            raise ValueError('State-data Liberty readback differs from the selected measurements')
        if set(bounds) != set(observed['picoseconds']) or any(
                len(pair) != 2 or not 0 < pair[1]-pair[0] <= 20
                or abs(observed['picoseconds'][arc]-pair[1]) >= .001 for arc,pair in bounds.items()):
            raise ValueError('Liberty data constraint differs from repeated passing endpoint')
        return {arc:dict(failPassBracketPs=pair) for arc,pair in bounds.items()}
    from m02_dff_data_producer import data_proof
    proof=data_proof({k:v for k,v in request.items() if k not in ('extractedClockEvidence','extractedAssertionEvidence','extractedInputLoadEvidence','extractedQuietEvidence','wideAssertionEvidence','pairedClockEvidence')})
    if stored.get('extractedData')!=proof or observed!=parse_arcs(request,checked(observed['log'])):
        raise ValueError('Selected measurement or OpenSTA data readback differs')
    for arc,row in proof.items():
        if abs(observed['picoseconds'][arc]-row['failPassBracketPs'][1])>=0.001:
            raise ValueError('OpenSTA reads a different extracted boundary for '+arc)
    return proof


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('release_check',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    from m02_7t_dff_catalog import read
    record=read(args.release_check)
    library=checked(record['liberty'])
    cells={}
    for master,cell in record['cells'].items():
        request=load(cell['template'])
        if request['master']!=master: raise ValueError('Master mismatch')
        cells[master]=read_arcs(request,library,args.out/master)
    save(args.out/'data-arcs.json',dict(release=ref(args.release_check.resolve()),liberty=ref(library),cells=cells))
