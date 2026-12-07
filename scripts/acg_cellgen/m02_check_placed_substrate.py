"""KLayout geometry check for a continuous bulk path between placed VNB and a grounded tap."""
import os
import subprocess
import sys
from pathlib import Path
import pya
sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_7t_dff_catalog import read, ref, save
from m02_ibex_finish_from_floorplan import checked

directory=Path(evidence).resolve()
inventory=read(directory/'placed-tap-inventory.json')
grid=read(directory/'placed-grid-verified-v1/connectivity.json')
if grid['checkpoint']!=inventory['database'] or not grid['runs']['nominal']['connected']['VSS']:
    raise ValueError('Different checkpoint or unverified ground grid')
checked(inventory['database'])
probe=read(checked(inventory['geometry']))
trace=read(checked(probe['source']))
body=read(directory/'gds-body-controls.json')
if body['commonGds'] != trace['selectedGds']:
    raise ValueError('Well tap and selected GDS differ')
layout=pya.Layout()
layout.read(str(checked(trace['selectedGds'])))
top=layout.create_cell('m02_placed_substrate_probe')
dbu=inventory['dbuPerUm']
def coord(v):
    value=v/layout.dbu
    if abs(round(value)-value)>1e-6:
        raise ValueError('Coordinate not representable on GDS grid')
    return round(value)

rows={}
log=directory/'placed-body-instances.log'
exporter=Path(__file__).with_name('m02_export_body_placements.tcl').resolve()
raw=subprocess.check_output([str(checked(grid['openroad'])),'-no_init','-exit',str(exporter)],
                            env=dict(os.environ,M02_PLACED_DB=str(checked(inventory['database']))),timeout=60)
def placement_rows(text):
    return [line for line in text.splitlines() if line.startswith(('DBU ','INST\t'))]
lines=placement_rows(raw.decode())
if lines!=placement_rows(log.read_text()):
    raise ValueError('Archived placements differ from the selected OpenROAD database')
if [line for line in lines if line.startswith('DBU ')]!=['DBU '+str(dbu)]:
    raise ValueError('Database units differ')
for line in lines:
    if not line.startswith('INST\t'):continue
    _,inst,master,orient,x,y,vnb,vgnd=line.split('\t')
    transform=pya.Trans({'R0':pya.Trans.R0,'MX':pya.Trans.M0}[orient],
                        coord(int(x)/dbu),coord(int(y)/dbu))
    cell=layout.cell(master)
    if cell is None or inst in rows:raise ValueError('Missing GDS master or duplicate instance '+inst)
    top.insert(pya.CellInstArray(cell.cell_index(),transform))
    rows[inst]=(cell,transform,vnb,vgnd)
placement=read(directory/'placed-rail-reconnected.json')
if len(rows)!=placement['instances']:raise ValueError('Incomplete instance inventory')

def region(cell,layer,window=None):
    layer_id=layout.find_layer(*layer)
    if layer_id is None:return pya.Region()
    it=cell.begin_shapes_rec(layer_id) if window is None else cell.begin_shapes_rec_touching(layer_id,window)
    return pya.Region(it).merged()

def links(space,terminals,tap):
    for polygon in space.merged().each():
        component=pya.Region(polygon)
        if (terminals-component).is_empty() and (tap-component).is_empty():return True
    return False

results={}
for target in inventory['affected']:
    cell,t,vnb,vgnd=rows[target['instance']]
    tap,tt,_,ground=rows[target['closestTap']['instance']]
    if (cell.name!=target['master'] or tap.name!=target['closestTap']['master']
        or vnb!='VSS' or vgnd!='VSS' or ground!='VSS'):raise ValueError('Unexpected ground assignment')
    verified=body['masters'][tap.name]['measurement']['bodyContactExtraction']
    local=(region(tap,(65,44)) & region(tap,(94,20))) - (region(tap,(93,44))+region(tap,(64,20)))
    if local.area()!=verified['groundContactAreaQuantum2'] or abs(layout.dbu-.00025)>1e-12:
        raise ValueError('Local tap differs from the extracted body-to-metal contact')
    contact=local.transformed(tt)
    points=region(cell,(122,16)).transformed(t)
    for box in trace['masters'][cell.name]['sourceLefUm']:
        points.insert(pya.Box(*map(coord,box)).transformed(t))
    if points.is_empty() or contact.is_empty():raise ValueError('Empty terminal geometry')
    roi=(points.bbox()+contact.bbox()).enlarged(coord(.25))
    bulk=pya.Region(roi)-(region(top,(64,20),roi)+region(top,(64,18),roi))
    if not links(bulk,points,contact):raise ValueError('No continuous local bulk component')
    x=(points.bbox().left+contact.bbox().right)//2
    if not contact.bbox().right<x<points.bbox().left:raise ValueError('Expected tap left of target')
    wall=pya.Region(pya.Box(x,roi.bottom,x+coord(.02),roi.top))
    if links(bulk-wall,points,contact):raise ValueError('Isolation stripe did not interrupt the path')
    results[target['instance']]=dict(master=cell.name,orientation=target['orientation'],tap=target['closestTap']['instance'],
        roiGdsDbu=[roi.left,roi.bottom,roi.right,roi.top],connected=True,isolationStripeControlConnected=False)
save(Path(output).resolve(),dict(database=inventory['database'],selectedGds=trace['selectedGds'],inventory=ref(log),
     placementProbe=ref(exporter),sourceInventory=ref(directory/'placed-tap-inventory.json'),ground=ref(directory/'placed-grid-verified-v1/connectivity.json'),
     tapEvidence=ref(directory/'gds-body-controls.json'),checker=ref(Path(__file__).resolve()),
     instanceCount=len(rows),results=results,
     scope='Local planar bulk geometry outside nwell and deep nwell to a verified VSS tap. No extracted resistance or signoff.'))
