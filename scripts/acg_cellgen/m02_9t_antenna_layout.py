"""Build a diagnostic 9T antenna layout from the official junction and selected research body tap."""
import hashlib
import json
from pathlib import Path
import pya


def checked(ref):
    file=Path(ref['path'])
    if hashlib.sha256(file.read_bytes()).hexdigest()!=ref['sha256']:
        raise ValueError('Changed source '+str(file))
    return file


def run(official,physical,out):
    source=json.loads(Path(official).read_text())
    research=json.loads(Path(physical).read_text())
    tap,=[b for b in research['bindings'] if b['role']=='well_tap']
    ref=pya.Layout()
    ref.read(str(checked(source['source'])))
    diode=ref.cell(source['master']['cell'])
    layout=pya.Layout()
    layout.read(str(checked(tap['gds'])))
    cell,=layout.top_cells()
    assert cell.name==tap['master'] and not cell.child_instances() and not diode.child_instances()
    assert layout.dbu==ref.dbu==0.00025
    short=research['point'].startswith('h7-')
    cell.name='research_7t_antenna_v1' if short else 'research_9t_antenna_v3'
    h=8400 if short else 10800
    shift=1920 if short else 0
    tap_width=4080+shift
    assert tap_width==tap['widthNm']*4
    # Route the grounded substrate contact around the complete active junction.
    right=18360+shift
    def draw(pair,box):
        cell.shapes(layout.layer(*pair)).insert(pya.Box(*box))
    for pair,bottom,top in [((81,12),0,h),
                            ((68,20),-280,280),((68,20),h-280,h+280)]:
        draw(pair,(tap_width,bottom,right,top))
    # Copy the official n+ junction, implant, licon array and diode recognition layer.
    notch=6760 if short else 8800
    draw((64,20),(tap_width,notch,right,h+1720))
    draw((64,20),(14640+shift,4720,right,notch))
    outer=pya.Region(pya.Box(5840+shift,0 if short else 160,13880+shift,6200 if short else 7840))
    inner=pya.Region(pya.Box(6720+shift,640 if short else 1040,13000+shift,5560 if short else 6960))
    ring=(outer-inner)+pya.Region(pya.Box(2100+shift//2,1600,6500+shift,2400))
    cell.shapes(layout.layer(65,44)).insert(ring.merged())
    cell.shapes(layout.layer(94,20)).insert(ring.sized(520).merged())
    dx,dy=8000+shift,940 if short else 1800
    draw((93,44),(dx+100,dy+260,dx+3660,dy+4060))
    for pair in [(65,20),(66,44),(81,23)]:
        shapes=list(diode.shapes(ref.find_layer(*pair)).each())
        assert len(shapes)==(4 if pair==(66,44) else 1)
        for shape in shapes:
            assert shape.is_box()
            cell.shapes(layout.layer(*pair)).insert(shape.box.moved(dx,dy))
    # Official signal conductor is the isolated LI rectangle over the four licon cuts.
    plates=[s.box for s in diode.shapes(ref.find_layer(67,20)).each() if s.is_box()]
    plate,=plates
    cell.shapes(layout.layer(67,20)).insert((plate & pya.Box(0,0,3680,4700)).moved(dx,dy))
    draw((67,44),(dx+1600,2200+dy,dx+2280,2880+dy))
    draw((68,20),(dx+1320,1840+dy,dx+2560,3240+dy))
    cell.shapes(layout.layer(68,5)).insert(pya.Text('DIODE',pya.Trans(dx+1940,2540+dy)))
    target=Path(out)
    target.mkdir(exist_ok=True,parents=True)
    gds=target/'candidate.gds'
    layout.write(str(gds))
    check=pya.Layout()
    check.read(str(gds))
    checkcell,=check.top_cells()
    assert checkcell.name==cell.name
    def geom(layout,cell,pair):
        return pya.Region(cell.begin_shapes_rec(layout.layer(*pair))).merged()
    diff=geom(check,checkcell,(65,20))
    active=geom(ref,diode,(65,20)).moved(dx,dy)
    assert (diff ^ active).is_empty() and (diff & geom(check,checkcell,(64,20))).is_empty()
    assert (diff - geom(check,checkcell,(93,44))).is_empty()
    checked(tap['gds'])
    checked(source['source'])
    data=dict(master=cell.name,gds=dict(path=str(gds.resolve()),sha256=hashlib.sha256(gds.read_bytes()).hexdigest()),
              bodyTap=tap['gds'],junction=source['source'],sourceMaster=diode.name,
              signalDiffusionAreaUm2=round(diff.area()*check.dbu**2,8),eligible=False)
    (target/'geometry.json').write_text(json.dumps(data,indent=2)+'\n')


if 'official' in globals():
    run(official,physical,out)
