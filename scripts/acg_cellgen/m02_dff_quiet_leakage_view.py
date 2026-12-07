"""Build a twelve-state leakage view and exercise each condition in OpenSTA."""
import argparse
import math
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from char_bridge import attribute, groups
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_verify_dff_quiet_leakage import verify
from m02_dff_quiet_leakage import run as acquire


def probe(library, req, rows, work):
    pins = req['pins']
    ctrl = 'R' if req['asyncControl']['kind']=='reset' else 'S'
    verilog = 'module top(input D,C,A,output Q); '+req['master']+' x('
    ports = [('D','D'),('CLK','C'),('async','A'),('Q','Q')]
    (work/'probe.v').write_text(verilog+','.join('.'+pins[p]+'('+n+')' for p,n in ports)+'); endmodule\n')
    commands = ['read_liberty $::env(M02_LIB)','read_verilog probe.v','link_design top']
    for key, (state, _) in rows.items():
        commands.append('puts BEGIN_'+key)
        for port, role in [('D','D'),('C','C'),('A',ctrl)]:
            commands.append(f'set_power_activity -input_ports {port} -density 0 -duty {state[role]}')
        commands.extend([f'set_power_activity -pins x/Q -density 0 -duty {state["Q"]}',
                         'report_power -instances x -digits 12'])
    script = work/'probe.tcl'
    script.write_text('\n'.join(commands+['exit','']))
    output = subprocess.run(['/usr/local/bin/sta','-threads','1','-no_init',script.name],
        cwd=work, env=dict(os.environ,M02_LIB=str(library.resolve())), capture_output=True,
        text=True,check=True,timeout=30)
    text = output.stdout+output.stderr
    (work/'opensta.log').write_text(text)
    if re.search(r'\b(?:Warning|Error):',text):
        raise ValueError('OpenSTA diagnostic in leakage test')
    observed = {}
    for block in text.split('BEGIN_')[1:]:
        key = block.splitlines()[0]
        record, = [line.split() for line in block.splitlines() if line.split()[-1:]==['x']]
        watts = float(record[2])
        if not math.isclose(watts, rows[key][1], rel_tol=2e-6, abs_tol=1e-18):
            raise ValueError(f'{key}: OpenSTA leakage {watts} differs from measured {rows[key][1]}')
        observed[key] = watts
    if observed.keys()!=rows.keys():
        raise ValueError('Missing OpenSTA leakage states')
    return observed


def build(index, publication, out):
    proof = verify(index.resolve(),publication.resolve())
    if not proof['complete']:
        raise ValueError('Missing quiet states: '+', '.join(proof['missing']))
    req = read(publication/'request.json')
    base = checked(read(publication/'published-check.json')['liberty'])
    source = base.read_text()
    (master,_), = groups(source,'cell')
    if master.strip('"') != req['master'] or attribute(source,'leakage_power_unit') != '1nW':
        raise ValueError('Different Liberty master or leakage unit')
    states = read(checked(proof['measurement']))['states']
    pins = req['pins']
    ctrl = 'R' if req['asyncControl']['kind']=='reset' else 'S'
    rows = {k:(states[k]['state'], v['integratedWatts']['direct']) for k,v in proof['states'].items()}
    pattern = r'(?m)^    leakage_power\s*\(\)\s*\{[^{}]*\}[ \t]*\n'
    if len(groups(source,'leakage_power'))!=4:
        raise ValueError('Expected previously published four-state leakage')
    blocks = []
    for key,(state,watts) in sorted(rows.items()):
        terms = [('' if state[k] else '!')+pins[p] for k,p in [('Q','Q'),('D','D'),('C','CLK'),(ctrl,'async')]]
        blocks.append('    leakage_power () {\n      when : "'+' & '.join(terms)+'";\n'
                      +f'      value : {watts*1e9:.16g};\n    }}\n')
    # Restrict replacement to the existing contiguous leakage section of this single cell.
    start = source.index('    leakage_power ()')
    stop = source.index('    pin (',start)
    if re.sub(pattern,'',source[start:stop]).strip():
        raise ValueError('Unexpected syntax in leakage section')
    source = source[:start]+''.join(blocks)+source[stop:]
    source,count = re.subn(r'(\bcell_leakage_power\s*:\s*)[^;]+;',
        lambda m:m[1]+format(max(w for _,w in rows.values())*1e9,'.16g')+';',source)
    if count!=1 or len(groups(source,'leakage_power'))!=12:
        raise ValueError('Invalid generated leakage table')
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp)/'view'
        stage.mkdir()
        lib = stage/'candidate.lib'
        lib.write_text(source)
        results = probe(lib,req,rows,stage)
        save(stage/'verification.json',dict(baseLiberty=ref(base),measurement=proof['measurement'],
             libertySha256=ref(lib)['sha256'],openstaWatts=results))
        if out.exists():
            for name in ('candidate.lib','verification.json','probe.v','probe.tcl'):
                if (out/name).read_bytes() != (stage/name).read_bytes():
                    raise ValueError('Different stored DFF leakage view: '+name)
        else:
            stage.rename(out)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('measurement','publication','output'):
        p.add_argument(arg,type=Path)
    p.add_argument('--acquire',action='store_true',
                   help='Measure missing quiet states and replay prior captures before building')
    args = p.parse_args()
    if args.acquire:
        if args.measurement.name != 'leakage.json':
            p.error('--acquire requires a measurement path ending in leakage.json')
        acquire(args.publication.resolve(),args.measurement.parent.resolve(),None)
    build(args.measurement,args.publication,args.output)
