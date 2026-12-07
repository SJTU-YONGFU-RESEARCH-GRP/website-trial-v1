"""Compare a web-selected latch Liberty in OpenSTA with the corresponding measured event energies."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess

from m02_check_selected_latch import manifest_output
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
from sequential_energy_mapping_v1 import map_events


def verify(selected,out):
    context=read(selected)
    if 'measuredManifest' not in context:
        raise ValueError('A replayed measured latch is required')
    manifest=load(context['measuredManifest'])
    req=load(context['request'])
    lib=checked(context['selectedLiberty'])
    plan=load(context['plan'])
    report=load(context['characterization'])
    if (checked(plan['branches']['treatment']['liberty'])!=lib or report['manifest']['sha256'] != context['measuredManifest']['sha256']
            or manifest['inputRequest']['sha256']!=context['request']['sha256']
            or req['cellName']!=context['master']):
        raise ValueError('Inconsistent selected latch inputs')
    result_file=manifest_output(context['measuredManifest'], 'result')
    result_ref=ref(result_file)
    if result_ref['sha256']!=manifest['outputs']['result']['sha256'] or result_ref['sha256']!=context['outputSha256']['result']:
        raise ValueError('Stored latch characterization result differs')
    result=read(result_file)
    return probe(req,result,lib,out,dict(selected=ref(selected),coordinate=context['coordinate']))


def verify_publication(root,out):
    from m02_verify_latch_publication import check
    proof=check(root/'workflow',root/'producer')
    if proof!=read(root/'published-check.json'): raise ValueError('Published latch proof changed')
    workflow=read(root/'workflow/receipt.json')
    artifact,=[a for stage in workflow['workflow']['stages'] for a in stage['artifacts'] if a['role']=='liberty']
    lib=checked(dict(path=str(Path(workflow['storageRoot'])/artifact['relativePath']),sha256=proof['liberty']))
    return probe(read(root/'request.json'),read(root/'producer/result.json'),lib,out,
                 dict(publication=ref(root/'published-check.json'),workflow=workflow['workflow']['id'],scale=proof['scale']))


def probe(req,result,lib,out,identity):
    contract=req['contract']
    energies={}
    slew,=contract['grids']['slewsSeconds']
    cap,=contract['grids']['loadsFarads']
    condition,=contract['conditions']
    pairs=load(req['capacitanceRequest'])['pairedEvents']
    for key,row in result['records'].items():
        metric,event,pvt,grid=json.loads(key)
        if metric!='eventEnergy': continue
        direct=load(pairs[key]['direct']['measurement'])
        if (row['unit']!='J' or row['value']!=direct['signedDiagnosticInternalEnergyJoules'] or
                event in energies or condition!=pvt or grid!=[slew,cap]):
            raise ValueError('Unexpected measured event')
        energies[event]=row['value']
    groups=map_events(contract['kind'],contract['events'])
    if len(energies)!=12 or {e for edges in groups.values() for e in edges.values()}!=set(energies):
        raise ValueError('Missing latch events')
    means={key:sum(energies[e] for e in edges.values())/2 for key,edges in groups.items()}
    pins=contract['pins']
    master=req['cellName']
    if not all(re.fullmatch(r'[a-zA-Z_][a-zA-Z_0-9]*',x) for x in [master,*pins.values()]):
        raise ValueError('Invalid identifiers')
    out.mkdir(parents=True,exist_ok=True)
    bench=out/'probe.v'
    bench.write_text('module top(input D,G,output Q); '+master+' x('+','.join('.'+pins[k]+'('+k+')' for k in ('D','G','Q'))+'); endmodule\n')
    checks=[]
    # Density in transitions/ns. For balanced activity OpenSTA weights the two output-related pins equally.
    for name,gate_density,gate_duty,q_density,q_duty in [
            ('balanced',.001,.5,.001,.5),('transparent',0,0,.001,.5),
            ('hold-low',0,1,0,0),('hold-high',0,1,0,1)]:
        if name=='balanced':
            internal=sum(m*(.25 if k[0]=='input' else .5) for k,m in means.items())*1e6
        elif name=='transparent':
            internal=means['output','D',(('G',0),)]*1e6
        else:
            internal=means['input','D',(('G',1),('Q',q_duty))]*1e6
        switching=.5*cap*(condition['vddV']-condition['vssV'])**2*q_density*1e9
        script=out/(name+'.tcl')
        script.write_text('\n'.join(['read_liberty $::env(M02_SELECTED_LIB)','read_verilog probe.v','link_design top',
            f'set_load {cap*1e12} [get_ports Q]',f'set_input_transition {slew*1e9} [all_inputs]',
            'set_power_activity -input_ports D -density .001 -duty .5',
            f'set_power_activity -input_ports G -density {gate_density} -duty {gate_duty}',
            f'set_power_activity -pins x/Q -density {q_density} -duty {q_duty}','report_power -instances x -digits 12','exit','']))
        log=out/(name+'.log')
        with log.open('w') as fp:
            subprocess.run(['/usr/local/bin/sta','-threads','1','-no_init',script.name],cwd=out,
                           env=dict(os.environ,M02_SELECTED_LIB=str(lib)),stdout=fp,stderr=subprocess.STDOUT,check=True,timeout=30)
        text=log.read_text()
        if re.search(r'\bError:',text): raise ValueError('OpenSTA error: '+str(log))
        row,=[r.split() for r in text.splitlines() if r.split()[-1:]==['x']]
        iw,sw,lw=map(float,row[:3])
        leakage=None
        if name.startswith('hold-'):
            values=[]
            for key,item in result['records'].items():
                metric,state,pvt,grid=json.loads(key)
                if metric=='leakage' and state in [f'D{d},G1,Q{q_duty}' for d in (0,1)]:
                    if item['unit']!='W' or grid or pvt!=condition: raise ValueError('Unexpected held leakage record')
                    values.append(item['value'])
            if len(values)!=2: raise ValueError('Missing held leakage measurements')
            leakage=sum(values)/2
        checks.append(dict(activity=name,internalW=iw,expectedInternalW=internal,switchingW=sw,expectedSwitchingW=switching,
                           leakageW=lw,expectedLeakageW=leakage,
                           verified=(math.isclose(iw,internal,rel_tol=2e-6,abs_tol=1e-15)
                                     and math.isclose(sw,switching,rel_tol=2e-6,abs_tol=1e-18)
                                     and (leakage is None or math.isclose(lw,leakage,rel_tol=2e-6,abs_tol=1e-18))),
                           diagnostics=[r for r in text.splitlines() if 'Warning:' in r],log=ref(log),script=ref(script)))
    result=dict(**identity,liberty=ref(lib),master=master,checks=checks,
                accepted=all(c['verified'] and not c['diagnostics'] for c in checks))
    save(out/'power-readback.json',result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('selected',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--publication',action='store_true',help='Read back a five-stage single-cell publication')
    args=p.parse_args()
    run=verify_publication if args.publication else verify
    result=run(args.selected.resolve(),args.output.resolve())
    print([(c['activity'],c['internalW'],c['expectedInternalW'],c['verified']) for c in result['checks']])
    raise SystemExit(0 if result['accepted'] else 1)
