"""Check the two SKY130HD VNB metadata discrepancies on the candidate's actual GDS and LEF."""
from fractions import Fraction
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import pya

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_7t_dff_catalog import load, read, ref
from m02_ibex_finish_from_floorplan import checked, save
import research_site_pdn_geometry_v1 as core
import research_site_pdn_measure_v1 as measure
from site_pdn_selected_measure_v1 import sky130hd_supplies, sky130hd_grid_marker


def marker_check(master, regions, labels, dbu, trace, grid):
    unit=measure.QUANTUM
    def source_boxes(rows):
        result=pya.Region()
        for row in rows:
            result.insert(pya.Box(*(measure.exact_integer(Fraction(str(v))/unit) for v in row)))
        return result
    raw=regions.get((122,16),pya.Region())
    abstract=source_boxes(trace['sourceLefUm'])
    if not (raw^source_boxes(trace['sourceGdsUm'])).is_empty():
        raise ValueError('VNB markers differ from upstream GDS')
    pin,=[p for p in master['pg'] if p['name']=='VNB' and p['kind']=='GROUND']
    scale=measure.exact_integer(Fraction(1,dbu)/unit)
    lef=pya.Region()
    for layer,*box in pin['rectangles']:
        if layer!='pwell': raise ValueError('Unexpected VNB layer')
        lef.insert(pya.Box(*(v*scale for v in box)))
    if not (lef^abstract).is_empty(): raise ValueError('VNB pins differ from upstream LEF')
    snapped=pya.Region()
    for poly in raw.merged().each():
        if not poly.is_box(): raise ValueError('Expected rectangular VNB access')
        b=poly.bbox()
        snapped.insert(pya.Box(*(round(Fraction(v,grid))*grid for v in (b.left,b.bottom,b.right,b.top))))
    if not (snapped^lef).is_empty(): raise ValueError('Manufacturing grid does not reproduce VNB')
    union=raw+lef
    ground,=[p for p in master['pg'] if p['name']=='VGND' and p['kind']=='GROUND']
    rail=pya.Region()
    for layer,*box in ground['rectangles']:
        if layer=='met1': rail.insert(pya.Box(*(v*scale for v in box)))
    if not (union-rail).is_empty() or not (union-regions.get((68,20),pya.Region())).is_empty():
        raise ValueError('VNB marker not backed by the ground rail')
    for layer in ((64,20),(64,18)):
        if not (union&regions.get(layer,pya.Region())).is_empty(): raise ValueError('VNB overlaps an isolating well')
    common=raw&lef
    hit=any(key==(64,59) and name=='VNB' and count>0 and any(poly.inside(pya.Point(x,y)) for poly in common.each())
            for (key,name,x,y),count in labels.items())
    if not hit: raise ValueError('No VNB label inside common access')
    # Re-run all other geometry, polarity and label checks with only the verified marker view snapped.
    normalized=dict(regions)
    normalized[(122,16)]=snapped
    result=sky130hd_supplies(master,dbu,normalized,labels,measure,pya)
    return dict(rawOutsideAreaUm2=float((lef-raw).area()*unit**2),commonAreaUm2=float(common.area()*unit**2),
                normalizedChecks=result)


def run(jobfile,tracefile,out):
    job=read(jobfile)
    q=load(load(job['measurementRequest'])['inputs']['request'])
    trace=read(tracefile)
    repository = checked(trace['source']['tech']).parents[4]
    with TemporaryDirectory() as temp:
        replay = Path(temp) / 'upstream.json'
        subprocess.run(['klayout', '-b', '-r', str(Path(__file__).with_name('m02_trace_well_markers.py')),
                        '-rd', 'repository=' + str(repository),
                        '-rd', 'report=' + str(checked(trace['measuredCandidate'])),
                        '-rd', 'output=' + str(replay)], check=True, stdout=subprocess.DEVNULL)
        if read(replay) != trace:
            raise ValueError('Upstream marker trace differs from pinned distributor replay')
    if set(trace['masters']) != {'sky130_fd_sc_hd__a2111o_1', 'sky130_fd_sc_hd__a2111oi_1'}:
        raise ValueError('Unexpected SKY130HD marker exception inventory')
    if q['selectedLef']!=trace['selectedLef'] or q['commonGds']!=trace['selectedGds']:
        raise ValueError('Wrong selected candidate geometry')
    tech=checked(q['technologyLef']).read_text()
    value,=re.findall(r'(?m)^\s*MANUFACTURINGGRID\s+([\d.]+)\s*;',tech)
    grid=measure.exact_integer(Fraction(value)/measure.QUANTUM)
    if Fraction(value)*1000!=trace['manufacturingGridNm']: raise ValueError('Different manufacturing grid')
    names=list(trace['masters'])
    if not set(names)<=set(q['selectedMasters']): raise ValueError('Unknown master')
    data=core.derive(tech,checked(q['selectedLef']).read_text(),names)
    layout=pya.Layout();layout.read(str(checked(q['commonGds'])))
    results={}
    for master in data['masters']:
        name=master['name']
        cell=layout.cell(name);cell.flatten(-1,False)
        regions,labels=measure.geometry(layout,cell,pya)
        def check(regions,labels): return marker_check(master,regions,labels,data['dbuPerUm'],trace['masters'][name],grid)
        result=check(regions,labels)
        controls={}
        for key,layer,shape in [('missingMarker',(122,16),pya.Region()),
                                ('shiftedMarker',(122,16),regions[(122,16)].moved(4,0)),
                                ('missingMetal',(68,20),pya.Region()),
                                ('addedWell',(64,20),regions[(64,20)]+regions[(122,16)])]:
            try: check({**regions,layer:shape},labels)
            except ValueError as error: controls[key]=str(error)
            else: raise ValueError('Undetected fault '+key)
        try: check(regions,{k:v for k,v in labels.items() if k[1]!='VNB'})
        except ValueError as error: controls['missingLabel']=str(error)
        else: raise ValueError('Undetected VNB label fault')
        managed = sky130hd_grid_marker(master,data['dbuPerUm'],regions,labels,measure,pya)
        projection = managed.pop('vnbGridProjection')
        if managed != result['normalizedChecks']:
            raise ValueError('Managed check and independently replayed geometry disagree')
        managed_controls = {}
        faults = [('missingMarker', (122,16), pya.Region()), ('shiftedMarker', (122,16), regions[(122,16)].moved(4,0)),
                  ('missingMetal', (68,20), pya.Region()), ('addedWell', (64,20), regions[(64,20)]+regions[(122,16)]),
                  ('addedDeepWell', (64,18), regions[(122,16)])]
        for key,layer,shape in faults:
            try: sky130hd_grid_marker(master,data['dbuPerUm'],{**regions,layer:shape},labels,measure,pya)
            except ValueError as error: managed_controls[key]=str(error)
            else: raise ValueError('Managed check missed '+key)
        try: sky130hd_grid_marker(master,data['dbuPerUm'],regions,{k:v for k,v in labels.items() if k[1]!='VNB'},measure,pya)
        except ValueError as error: managed_controls['missingLabel']=str(error)
        else: raise ValueError('Managed check missed missing label')
        results[name]=dict(**result,controls=controls,managedProjection=projection,managedControls=managed_controls)
    save(out,dict(candidate=job['candidate'],measurement=job['measurementRequest'],trace=ref(tracefile),
                  tool=ref(Path(__file__)),gridNm=float(Fraction(value)*1000),masters=results))


run(Path(jobs).resolve(),Path(upstream).resolve(),Path(output).resolve())
