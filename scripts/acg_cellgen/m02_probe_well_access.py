"""Run under KLayout to inspect physical layers underlying the traced VNB markers."""
from pathlib import Path
import sys
import pya
sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_7t_dff_catalog import read, ref, save

trace_path=Path(trace).resolve()
source=read(trace_path)
from m02_ibex_finish_from_floorplan import checked
layout=pya.Layout()
layout.read(str(checked(source['selectedGds'])))
layers={'nwell':(64,20),'tap':(65,44),'nimplant':(93,44),'pimplant':(94,20),
        'diffusion':(65,20),'licon':(66,44),'li1':(67,20),'mcon':(67,44),'met1':(68,20),
        'substratePin':(122,16)}

def drawing(cell,layer):
    index=layout.find_layer(*layer)
    return pya.Region() if index is None else pya.Region(cell.begin_shapes_rec(index)).merged()


def box(coords):
    quantized=[round(x/layout.dbu) for x in coords]
    if any(abs(n*layout.dbu-v)>1e-12 for n,v in zip(quantized,coords)):
        raise ValueError('Marker off the GDS database grid')
    return pya.Region(pya.Box(*quantized))


records={}
for master,data in source['masters'].items():
    cell=layout.cell(master)
    regions={name:drawing(cell,pair) for name,pair in layers.items()}
    physical=(regions['tap'] & regions['pimplant']) - regions['nimplant']
    regions['pwellTap']=physical-regions['nwell']
    measurements=[]
    if len(data['sourceGdsUm'])!=len(data['sourceLefUm']):
        raise ValueError('VNB marker count differs')
    for raw,abstract in zip(data['sourceGdsUm'],data['sourceLefUm']):
        outlines={'gds':box(raw),'lef':box(abstract)}
        if not (outlines['gds']-regions['substratePin']).is_empty():
            raise ValueError('Current GDS differs from traced VNB marker')
        measurements.append({key:{name:(area & shapes).area() for name,shapes in regions.items()}
                             for key,area in outlines.items()})
    records[master]=dict(markers=measurements,cellPwellTapArea=regions['pwellTap'].area())
save(Path(output).resolve(),dict(source=ref(trace_path),checker=ref(Path(__file__).resolve()),unit='square GDS database units',
     dbuUm=layout.dbu,layers=layers,masters=records))
