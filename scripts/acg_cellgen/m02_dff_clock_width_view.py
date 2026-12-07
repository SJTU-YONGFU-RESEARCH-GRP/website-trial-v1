"""Add repeated clock pulse bounds to the selected DFF view and read them with OpenSTA."""
import argparse
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save
from m02_repeat_dff_clock_bounds import repeat
from support_role_resolver import lib_groups


def probe(request, library, level, width_ps, folder):
    pins = request['pins']
    pin_map = {'D':'D', 'CLK':'C', 'async':'A', 'Q':'Q'}
    identifiers = [request['master'], *(pins[name] for name in pin_map)]
    require(all(re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', s) for s in identifiers), 'invalid cell or pin name')
    ports = ', '.join(f'.{pins[k]}({port})' for k, port in pin_map.items())
    (folder/'probe.v').write_text(f'module probe(input D,C,A,output Q); {request["master"]} u({ports}); endmodule\n')
    # A short pulse of the selected polarity forces the check to appear in the report.
    period = max(2., 4*width_ps/1000.)
    short = width_ps/2000.
    # OpenSTA reports the worst pulse check. Leave the opposite phase long
    # enough to satisfy its own constraint when both polarities are present.
    cell = lib_groups(library.read_text(),'cell')[request['master']]
    pin = lib_groups(cell,'pin')[pins['CLK']]
    opposite = 'low' if level=='high' else 'high'
    other = re.findall(r'\bmin_pulse_width_'+opposite+r'\s*:\s*([\d.eE+-]+)\s*;',pin)
    if other:
        other_ns, = map(float,other)
        period = max(period,short+other_ns+0.001)
    fall = short if level == 'high' else period-short
    script = f"""read_liberty $::env(M02_STA_LIBERTY)
read_verilog probe.v
link_design probe
create_clock -name clk -period {period} -waveform {{0 {fall}}} [get_ports C]
report_check_types -min_pulse_width -verbose -digits 6
exit
"""
    (folder/'probe.tcl').write_text(script)
    log = folder/f'opensta-{level}.log'
    with log.open('w') as stream:
        subprocess.run([shutil.which('sta') or '/usr/local/bin/sta','-no_init','-exit','probe.tcl'], cwd=folder, timeout=30,
                       env=dict(os.environ, M02_STA_LIBERTY=str(library.resolve())), check=True,
                       stdout=stream, stderr=subprocess.STDOUT)
    text = log.read_text()
    require('Error:' not in text, 'OpenSTA reported an error')
    blocks = [b for b in text.split('Pin: ')[1:] if b.splitlines()[0].strip() == 'u/'+pins['CLK']]
    required = rf'^\s*([.\d]+)\s+required pulse width \({level}\)$'
    for block in blocks:
        want = re.search(required, block, re.M)
        actual = re.search(r'^\s*([.\d]+)\s+actual pulse width$', block, re.M)
        if want and actual and 'slack (VIOLATED)' in block:
            observed = float(want[1])*1000
            require(abs(observed-width_ps)<0.001 and abs(float(actual[1])-short)<1e-6,
                    'OpenSTA pulse value differs')
            return observed
    raise ValueError('OpenSTA did not report the selected clock pulse endpoint')


def add_width(text, request, level, width):
    anchor = '    pin ('+request['pins']['CLK']+') {'
    require(level in ('high','low') and width>0 and text.count(anchor)==1 and 'time_unit : "1ns"' in text,
            'Unsupported width, Liberty clock pin or unit')
    body = lib_groups(lib_groups(text,'cell')[request['master']],'pin')[request['pins']['CLK']]
    attribute = 'min_pulse_width_'+level
    require(attribute not in body, 'clock pin already defines the selected width')
    return text.replace(anchor,anchor+f'\n      {attribute} : {width/1000:.12g};')


def build(release, master, folders, output):
    delivery = read(release/'delivery.json')
    pair = read(checked(delivery['inputs']))['pair'][master]
    base = checked(pair['liberty'])
    request = read(checked(pair['template']))
    require(read(checked(pair['publication']))['liberty'] == pair['liberty'], 'base publication mismatch')
    text = base.read_text()
    bounds = {}
    for folder in folders:
        if folder.name == 'bidirectional-bound':
            from m02_joint_clock_bound import replay
            proof = replay(release, folder)
            level, source = proof['level'], proof['request']
        elif folder.name == 'common-bracket':
            from m02_dff_common_clock_bounds import shared
            proof = shared(release,folder.parent.parent)
            level, source = 'low', proof['request']
        elif folder.name == 'edge-relative':
            from m02_dff_low_clock_endpoints import verify
            proof = verify(release,folder.parent)
            level, source = 'low', proof['request']
        else:
            proof = (repeat(release,folder.parent,shared=True) if folder.name=='shared-screen'
                     else repeat(release,folder))
            screen = read(checked(read(checked(proof['pair']))['screen']))['inputs']
            level, source = screen['level'], screen['request']
        require(source==pair['template'] and proof['master']==master and proof['repeatedStatesAgree']
                and proof['candidate']==delivery['candidate'] and level not in bounds, 'wrong measurement or duplicate level')
        text = add_width(text,request,level,proof['endpointsPs'][1])
        bounds[level] = dict(source=ref(folder/'repeated-bounds.json'), failPassPs=proof['endpointsPs'])
    require(bounds, 'missing pulse-width evidence')
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)/'view'
        stage.mkdir()
        lib = stage/'candidate.lib'
        lib.write_text(text)
        def final_ref(p):
            return dict(ref(p), path=str(output/p.name))
        for level, record in bounds.items():
            record['openstaPs'] = probe(request,lib,level,record['failPassPs'][1],stage)
            record['openstaLog'] = final_ref(stage/f'opensta-{level}.log')
        save(stage/'verification.json', dict(candidate=delivery['candidate'], master=master, request=pair['template'],
             baseLiberty=pair['liberty'], liberty=final_ref(lib), bounds=bounds,
             scope='Selected capture direction, PVT, slew and load.'))
        if output.exists():
            proof = read(output/'verification.json')
            require(proof == read(stage/'verification.json'), 'Existing clock-width view differs')
            checked(proof['liberty'])
            for row in proof['bounds'].values():
                checked(row['openstaLog'])
        else:
            stage.rename(output)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('master')
    parser.add_argument('output',type=Path)
    parser.add_argument('measurements',type=Path,nargs='+')
    args=parser.parse_args()
    build(args.release.resolve(),args.master,[f.resolve() for f in args.measurements],args.output.resolve())
