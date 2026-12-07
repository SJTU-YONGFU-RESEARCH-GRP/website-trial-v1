"""Exercise each sampled inverter window with a native route and wire-open controls."""
from pathlib import Path
from tempfile import mkdtemp
import json
import os
import re
import runpy
import subprocess
import sys
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import save, checked
campaign=Path(sys.argv[1]).resolve()
root=Path(sys.argv[2]).resolve()
geometry=root/'physical.json'
physical=read(geometry)
plan=read(checked(physical['plan']))
for role in ('gds','lef','windows','lefEvidence','pv'):
    checked(physical[role])
if not read(checked(physical['pv']))['pass']:
    raise ValueError('Physical verification failed')
view=dict(centersNm={pin:sorted([x,y] for x,y,_ in group) for pin,group in plan['selected'].items()},lef=physical['lef'])
if set(view['centersNm']) not in ({'A','Y'},{'A','B','Y'},{'HI'},{'LO'},{'D','GATE_N','Q'},{'D','CLK','RN','Q'},{'D','CLK','SN','Q'}) or any(len(v)!=plan['count'] for v in view['centersNm'].values()):
    raise ValueError('Unexpected window declaration')
evidence=read(checked(physical['lefEvidence']))
site_height=evidence['siteHeightNm']
if site_height not in (2100,2700):
    raise ValueError('Unsupported route fixture row height')
receipt = root/'route.json'
if receipt.exists():
    from m02_interdigit_composed_access import verify_contact_cases
    existing = read(receipt)
    if existing['source'] != ref(geometry) or existing['coveredCentersNm'] != view['centersNm']:
        raise ValueError('Existing route differs from the selected physical design or pin windows')
    verify_contact_cases(existing, view['centersNm'], plan['count'])
    sys.exit(0)
out=Path(mkdtemp(prefix='route-',dir=root))
contacts=runpy.run_path(str(campaign/'m02-30-dual-nand-v1/route-access-v1/verify.py'))['contacts']
selector=Path(__file__).with_name('m02_select_native_access.py')
template_master='research_buf_2inv_v1_w3_0_disp1'
source=campaign/'m02-48-cell-access/route-buf-bottom-v2'/template_master
readback=(campaign/'m02-48-cell-access/route-ties-final-v2/research_tiehi_inv_v1/readback.tcl').read_text()
readback=readback.replace('{HI}','{'+' '.join(sorted(view['centersNm']))+'}').replace('research_tiehi_inv_v1',plan['master'])
binary=Path.home()/'OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad'
cases={}
covered={pin:set() for pin in view['centersNm']}
for i,name in enumerate(['window-1','window-2'][:plan['count']]):
    work=out/name
    work.mkdir(exist_ok=True)
    design=(source/'cell.def').read_text().replace(template_master,plan['master']).replace('w30_h2700',f'w30_h{site_height}')
    sampled_latch = plan['master'] == 'm02_interdigit_latch_n'
    aligned_fixture = sampled_latch or 'CLK' in covered
    latch = 'GATE_N' in covered and not sampled_latch
    if latch:
        # The 66.54 um composed latch needs a wider row and die than the buffer fixture.
        design=design.replace('33120 27200','99360 27200').replace('DO 1104 BY','DO 3312 BY')
    composite_logic = 'B' in covered or (set(covered)=={'A','Y'} and bool(evidence.get('compositeBoundary')))
    composite_constant = len(covered)==1 and bool(evidence.get('compositeBoundary'))
    if composite_logic or composite_constant:
        width_nm=round(evidence['compositeBoundary']['sizeDbu'][0]*float(evidence['dbuUm'])*1000)
        sites=max(1104,(13800+width_nm+13800+29)//30) if width_nm>18600 else 1104
        design=design.replace('33120 27200',f'{sites*30} 27200').replace('DO 1104 BY',f'DO {sites} BY')
    if 'B' in covered or latch:
        bx=13800+view['centersNm']['GATE_N' if latch else 'B'][i][0]
        design=design.replace('PINS 2 ;','PINS 3 ;').replace('END PINS',
            f'- B + NET B + DIRECTION INPUT + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {bx} 26500 ) N ;\nEND PINS')
        design=design.replace('NETS 2 ;','NETS 3 ;').replace('END NETS','- B ( PIN B ) ( u_cell B ) + USE SIGNAL ;\nEND NETS')
    terminals=[('A',32400),('Y',700)]
    if composite_logic and sites>1104:
        # Give each signal an external terminal on the same vertical routing track.
        for pin in ('A','Y'):
            x=13800+view['centersNm'][pin][i][0]
            pattern=r'(- '+pin+r' \+ NET .*?\+ LAYER ).*?( N ;)'
            design,n=re.subn(pattern,lambda m:m[1]+f'met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {x} 680 )'+m[2],design)
            if n!=1: raise ValueError('Missing DEF terminal '+pin)
        terminals=[]
    if latch:
        design=re.sub(r'\b[ABY]\b',lambda m:{'A':'D','B':'GATE_N','Y':'Q'}[m[0]],design)
        terminals=[('D',700),('Q',98660)]
    if len(covered)==1:
        pin,=covered
        design=re.sub(r'(?m)^- A .*\n','',design)
        design=re.sub(r'\bY\b',pin,design).replace('PINS 2 ;','PINS 1 ;').replace('NETS 2 ;','NETS 1 ;')
        terminals=[(pin,700)]
        if composite_constant:
            x=13800+view['centersNm'][pin][i][0]
            pattern=r'(- '+pin+r' \+ NET .*?\+ LAYER ).*?( N ;)'
            design,n=re.subn(pattern,lambda m:m[1]+f'met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {x} 680 )'+m[2],design)
            if n!=1: raise ValueError('Missing constant output terminal '+pin)
            terminals=[]
    if aligned_fixture:
        terminals=[]
    for pin,x in terminals:
        _,y=view['centersNm'][pin][i]
        pattern=r'(- '+pin+r' \+ NET .*?\+ LAYER ).*?( N ;)'
        design,n=re.subn(pattern,lambda m:m[1]+f'met1 ( -160 -130 ) ( 160 130 ) + FIXED ( {x} {10200+y} )'+m[2],design)
        if n!=1: raise ValueError('Missing DEF terminal '+pin)
    if aligned_fixture:
        evidence=read(checked(physical['lefEvidence']))
        width_dbu=evidence['compositeBoundary']['sizeDbu'][0]
        width_nm=round(width_dbu*float(evidence['dbuUm'])*1000)
        sites=(13800+width_nm+13800+29)//30
        design=design.replace('33120 27200',f'{30*sites} 27200').replace('DO 1104 BY',f'DO {sites} BY')
        pins=[]
        nets=[]
        for pin,centers in view['centersNm'].items():
            x=13800+centers[i][0]
            direction=evidence['pinDirections'][pin]
            y=680 if pin in ('D','Q') else 26500
            pins.append(f'- {pin} + NET {pin} + DIRECTION {direction} + USE SIGNAL + LAYER met2 ( -130 -160 ) ( 130 160 ) + FIXED ( {x} {y} ) N ;')
            nets.append(f'- {pin} ( PIN {pin} ) ( u_cell {pin} ) + USE SIGNAL ;')
        design=re.sub(r'(?ms)^PINS 2 ;.*?^END NETS', '\n'.join([f'PINS {len(pins)} ;',*pins,'END PINS',f'NETS {len(nets)} ;',*nets,'END NETS']),design)
    (work/'cell.def').write_text(design)
    tcl,n=re.subn(r'(?m)^read_lef /[^\n]+$','read_lef '+str(checked(view['lef'])),(source/'route.tcl').read_text())
    if n!=1: raise ValueError('Missing template cell LEF')
    setup,detail=tcl.split('detailed_route ',1)
    setup=setup.replace('pin_access -min_access_points 1',f"pin_access -min_access_points {plan['count']}")
    large_sample = sampled_latch or (plan['master'].startswith('m02_interdigit_dff_') and width_nm>300000)
    if large_sample:
        setup = setup.replace('pin_access -min_access_points','pin_access -via_in_pin_bottom_layer met2 -min_access_points')
        detail = '-via_in_pin_bottom_layer met2 '+detail
    (work/'global.tcl').write_text(setup+'write_db $root/global.odb\n')
    targets={pin:centers[i] for pin,centers in view['centersNm'].items()}
    with (work/'global.log').open('w') as stream:
        subprocess.run([binary,'-no_init','-threads','1','-exit',work/'global.tcl'],stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=240 if large_sample else 60)
    with (work/'selection.log').open('w') as stream:
        subprocess.run([binary,'-no_init','-threads','1','-exit','-python',selector],cwd=work,stdout=stream,stderr=subprocess.STDOUT,
                       env=dict(os.environ,M02_PIN_TARGETS=json.dumps(targets)),check=True,timeout=60)
    tcl='set root [file dirname [file normalize [info script]]]\nread_db $root/selected.odb\nset_thread_count 1\ndetailed_route '+detail
    (work/'route.tcl').write_text(tcl)
    (work/'readback.tcl').write_text(readback)
    for script,log,env in [('route','route',{}),('readback','readback',{})]+[('readback','open-'+pin,{'REMOVE_SIGNAL':pin}) for pin in sorted(covered)]:
        with (work/(log+'.log')).open('w') as stream:
            subprocess.run([binary,'-no_init','-threads','1','-exit',work/(script+'.tcl')],stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=60,env=dict(os.environ,**env))
    if (work/'drc.rpt').read_bytes() or 'Read back all routed signals' not in (work/'readback.log').read_text():
        raise ValueError('Native routing or connectivity failed')
    routed=(work/'routed.def').read_text()
    for pin in covered:
        if 'Detected open signal '+pin not in (work/('open-'+pin+'.log')).read_text():
            raise ValueError('Wire-open control missed '+pin)
        net,=re.findall(r'- '+pin+r' \( PIN '+pin+r' \) \( u_cell '+pin+r' \) \+ USE SIGNAL\s+(.*?) ;',routed,re.S)
        sites={(x-13800,y-10200) for x,y in contacts(net)}
        if tuple(targets[pin]) not in sites:
            raise ValueError('Directed route missed selected contact: '+pin)
        covered[pin].update(sites.intersection(map(tuple,view['centersNm'][pin])))
    cases[name]=dict(layout=ref(work/'routed.def'),database=ref(work/'routed.odb'),route=ref(work/'route.log'),openChecks=[ref(work/f'open-{pin}.log') for pin in sorted(covered)])
    cases[name]['drc']=ref(work/'drc.rpt')
    cases[name]['connectivity']=ref(work/'readback.log')
    cases[name]['nativeSelection']=ref(work/'native-selection.json')
centers={pin:[list(xy) for xy in sorted(points)] for pin,points in covered.items()}
if centers!=view['centersNm']: raise ValueError('Routed contacts differ from the sampled windows')
save(root/'route.json',dict(source=ref(geometry),coveredCentersNm=centers,cases=cases))
