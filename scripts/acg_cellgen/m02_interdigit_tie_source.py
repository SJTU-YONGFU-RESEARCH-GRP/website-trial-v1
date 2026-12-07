"""Generate candidate constant cells from a selected two-inverter buffer and test the sources."""
import argparse
import math
import os
import re
from pathlib import Path
import subprocess
from tempfile import mkdtemp

from m02_7t_latch_measure_v1 import TEMPLATE
from m02_buffer_placement import buffer_netlist, checked, load, read, ref, save


def generate(campaign, height, function, physical=None):
    catalog = read(campaign/'sampled-cell-identities.json')['catalog']
    cells = [c for c in load(catalog)['cells'] if c['height']==height]
    tie, = [c for c in cells if c['function']==function]
    buffer, = [c for c in cells if c['function']=='BUF']
    reference = buffer_netlist(tie)
    donor = buffer_netlist(buffer)
    pin, level = ('HI',1) if function=='TIEHI' else ('LO',0)
    rail = 'VDD' if level else 'VSS'
    master = tie['subckt']+'_two_stage'
    folder = campaign/'interdigit-constant-source-v1'/f'h{height}'
    folder.mkdir(exist_ok=True,parents=True)
    trial = Path(mkdtemp(dir=folder,prefix=function.lower()+'-'))
    source = trial/'cell.sp'
    lines = [f'.subckt {master} {pin} VDD VSS']
    for line in donor.read_text().splitlines():
        if line.startswith('X'):
            name,*fields = line.split()
            terminals = [rail if x=='A' else pin if x=='Y' else x for x in fields[:4]]
            lines.append(' '.join([name,*terminals,*fields[4:]]))
    if len(lines)!=5 or reference.read_text().splitlines()[0].split()!=['.subckt',tie['subckt'],pin,'VDD','VSS']:
        raise ValueError('Unexpected donor or reference interface')
    source.write_text('\n'.join([*lines,f'.ends {master}','']))
    if physical is not None:
        proof = read(physical)
        if proof['physicalPass'] is not True or not checked(proof['gds']).is_file():
            raise ValueError('Expected a physically verified constant cell')
        source = checked(proof['reference'])
        header = source.read_text().splitlines()[0].split()
        if header[0] != '.subckt' or header[2:] != [pin,'VDD','VSS']:
            raise ValueError('Incorrect physical reference ports')
        master = header[1]
        strap = read(physical.parent/'strap-request.json')
        parent = read(checked(strap['physical']))
        parent_plan = read(checked(parent['plan']))
        if (parent_plan['variables']['cell_height_tracks'] != height or strap['pin'] != pin
                or strap['target'] != master):
            raise ValueError('Height or function differs from physical sample')
        donor = checked(proof['source'])
    config = load(tie['config'])
    model = checked(config['assets']['modelEntry'])
    if '.option scale=1u' not in model.read_text().lower():
        raise ValueError('Expected a model library using micrometre input units')
    def simulation_netlist(path, name):
        # The ACG sources use explicit SI suffixes; the ngspice library applies scale=1u.
        text,count = re.subn(r'\b([wl]=[0-9.]+)u\b',r'\1',path.read_text(),flags=re.I)
        if count != 2*sum(line.startswith('X') for line in text.splitlines()):
            raise ValueError('Unexpected transistor dimension units')
        result = trial/name
        result.write_text(text)
        return result
    ref_sim = simulation_netlist(reference,'reference-sim.sp')
    new_sim = simulation_netlist(source,'candidate-sim.sp')
    runtime = read(TEMPLATE)
    sim = checked(runtime['bindings']['simulator'])
    startup = checked(runtime['ngspiceStartup'])
    (trial/'spinit').write_bytes(startup.read_bytes())
    deck = trial/'compare.cir'
    loadrail = '0' if level else 'vdd'
    deck.write_text(f'''* Candidate and reference under opposing DC load
.lib "{model}" tt
.include "{ref_sim}"
.include "{new_sim}"
.temp 25
Vdd vdd 0 1.8
Xref original vdd 0 {tie['subckt']}
Xnew candidate vdd 0 {master}
Rref original {loadrail} 100k
Rnew candidate {loadrail} 100k
.control
set wr_singlescale
op
wrdata levels.dat v(original) v(candidate)
quit
.endc
.end
''')
    with (trial/'ngspice.log').open('w') as log:
        subprocess.run([str(sim),'-b',deck.name],cwd=trial,stdout=log,stderr=subprocess.STDOUT,
                       timeout=30,check=True,env=dict(os.environ,SPICE_SCRIPTS=str(trial),HOME=str(trial)))
    _,original,candidate = map(float,(trial/'levels.dat').read_text().split())
    if not all(math.isfinite(v) and (1.26<=v<=1.81 if level else -0.01<=v<=0.54) for v in (original,candidate)):
        raise ValueError('Source operating point did not reproduce the reference logic level')
    result=trial/'candidate-source.json'
    save(result,dict(height=height,function=function,master=master,source=ref(source),catalog=catalog,
                     donor=ref(donor),reference=ref(reference),model=ref(model),simulator=ref(sim),startup=ref(startup),
                     deck=ref(deck),simulationSources=[ref(ref_sim),ref(new_sim)],levels=ref(trial/'levels.dat'),referenceVolts=original,candidateVolts=candidate,
                     physical=ref(physical) if physical else None,stage='schematic-operating-point'))
    print(result,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('campaign',type=Path)
    parser.add_argument('height',type=int,choices=(7,9))
    parser.add_argument('function',choices=('TIEHI','TIELO'))
    parser.add_argument('--physical',type=Path)
    args=parser.parse_args()
    generate(args.campaign.resolve(),args.height,args.function,args.physical.resolve() if args.physical else None)
