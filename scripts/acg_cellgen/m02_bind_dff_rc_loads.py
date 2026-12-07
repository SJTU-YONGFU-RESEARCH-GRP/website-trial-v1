"""Bind extracted CLK-to-Q load tables to the corrected Ibex Liberty."""
import argparse
import json
import re
from pathlib import Path

from dff_producer import ref, require, sha, verify
from m02_dff_rc_load_sweep import interpret, stimulus
from repair_resize_semantics_v1 import library_cells

BASE = 'fe30830fbae49a5205d11a87efef21770ee1a61d2c045947a0878d526df2766d'
REQUESTS = {'research_nand_dff_reset_v1':'8fd6b2ae0ea23bab9138b1016cc315248718d34b4537d3d6c43f881686d3f3e5',
            'research_nand_dff_set_v1':'3731b2269e9390e174cc8f0a31e1ede05966dad8326d41e386503b5dbb406791'}


def read_measurements(path):
    data = json.loads(path.read_text())
    require(data['complete'] is True, 'extracted sweep incomplete')
    verify(data)
    req = json.loads(Path(data['request']['path']).read_text())
    master = req['master']
    require(REQUESTS.get(master)==data['request']['sha256'] and data['extracted']==req['extractedNetlist'], 'source mismatch')
    require(data['conditions']==req['conditions']==dict(corner='tt',temperatureC=25,vddV=1.8) and data['clockRampPs']==20, 'conditions mismatch')
    loads = json.loads(Path(data['loadSummary']['path']).read_text())['cells'][master]
    grid = sorted({*loads['rangePf'],loads['characterizationRangePf'][0],loads['medianPf'],loads['p95Pf']})
    require(grid==data['loadPf']==[m['loadPf'] for m in data['measurements']], 'incomplete load grid')
    rows = []
    for m in data['measurements']:
        require([o['stepPs'] for o in m['observed']]==[10,5], 'expected both time resolutions')
        values = []
        for o in m['observed']:
            require(Path(o['deck']['path']).read_text()==stimulus(req,m['loadPf'],o['stepPs']), 'stimulus mismatch')
            arcs = interpret(Path(o['wave']['path']))
            require(arcs==o['arcs'], 'stored crossings differ from waveform')
            values.append(arcs)
        require(all(abs(values[0][d][k]/values[1][d][k]-1)<=.05 for d in ('rise','fall') for k in ('delayNs','transitionNs')), 'step-size disagreement')
        rows.append(values[1])
    return master,grid,rows


def bind(base, inputs, output):
    require(sha(base)==BASE,'expected corrected SET and unit-fanout Ibex baseline')
    text = base.read_text()
    seen = {}
    for path in inputs:
        master,grid,rows = read_measurements(path)
        require(master not in seen,'duplicate DFF')
        original = library_cells(text)[master]
        cell = original
        axis = ', '.join(format(v,'.16g') for v in grid)
        template = 'm02_rc_load_'+master
        for sense in ('rise','fall'):
            for field,group in [('delayNs','cell_'+sense),('transitionNs',sense+'_transition')]:
                numbers = ', '.join(format(r[sense][field],'.16g') for r in rows)
                pattern = rf'{group} \(scalar\) \{{ values \("[^"]+"\); \}}'
                cell,count = re.subn(pattern,f'{group} ({template}) {{ values ("{numbers}"); }}',cell)
                require(count==1,'expected unique clock scalar for '+group)
        marker = 'lu_table_template (scan_nldm)'
        require(text.count(marker)==1 and text.count(original)==1,'ambiguous base library')
        decl = f'lu_table_template ({template}) {{\n    variable_1 : total_output_net_capacitance;\n    index_1 ("{axis}");\n  }}\n'
        text = text.replace(original,cell).replace(marker,decl+marker)
        seen[master] = dict(measurements=ref(path),loadPf=grid)
    require(set(seen)==set(REQUESTS),'both extracted DFFs required')
    output.mkdir(parents=True,exist_ok=False)
    lib = output/'extracted-loads.lib'
    lib.write_text(text)
    (output/'binding.json').write_text(json.dumps(dict(base=ref(base),output=ref(lib),cells=seen,
        scope='Extracted CLK-to-Q delay and output transition at one clock slew and TT. Setup and hold retain source measurements.'),indent=2)+'\n')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('inputs',nargs=2,type=Path)
    args = parser.parse_args()
    bind(args.base,args.inputs,args.output)
