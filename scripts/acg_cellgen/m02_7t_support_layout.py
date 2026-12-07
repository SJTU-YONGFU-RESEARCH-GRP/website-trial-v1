"""Build 7T tap/fillers with native contact coordinates and selected INV row boundaries."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path
import klayout.db as k


def ref(path):
    return dict(path=str(path.resolve()),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def checked(item):
    path=Path(item['path'])
    assert ref(path)['sha256']==item['sha256']
    return path


def native_plan(src,out):
    profile=json.loads((src/'profile.json').read_text())['lockedInputs']
    headers={'nativeHeader':'Sky130BodyTapPlan.h','nativeGeometry':'Sky130GeometryPlan.h','nativeContact':'Sky130ContactGeometry.h'}
    for key,name in headers.items():
        data=(src/Path(profile[key]['path']).name).read_bytes()
        assert hashlib.sha256(data).hexdigest()==profile[key]['sha256']
        (out/name).write_bytes(data)
    driver=Path(__file__).with_name('research_support_taps.cpp')
    binary=out/'native-tap'
    subprocess.run(['g++','-std=c++17','-I',str(out),str(driver),'-o',str(binary)],check=True,timeout=20)
    args=[str(binary),'750','2100']
    raw=subprocess.check_output(args,text=True,timeout=5)
    (out/'plan.txt').write_text(raw)
    return [line.split() for line in raw.splitlines()]


def generate(manifest,native,spice,out):
    out.mkdir(parents=True,exist_ok=True)
    reg=json.loads(manifest.read_text())['selection']['cells']
    inv,=[c for c in reg if c['masterName']=='sky130_inverter_w2_0']
    pv=json.loads(checked(inv['evidence']['pv']).read_text())
    assert pv['pass'] and pv['input_sha256']['/work/input/cell.sp']==ref(spice)['sha256']
    layout=k.Layout()
    layout.read(str(checked(inv['gds'])))
    invcell=layout.cell(inv['masterName'])
    assert layout.dbu==0.00025 and not invcell.child_instances()
    def raw(cell,pair):
        return k.Region(cell.begin_shapes_rec(cell.layout().layer(*pair))).merged()
    boundary=raw(invcell,(81,12)).bbox()
    assert boundary.bottom==boundary.left==0 and boundary.height()==8400
    edge=k.Region(k.Box(0,-4000,1,16000))
    well=(raw(invcell,(64,20))&edge).bbox()
    assert (well.bottom,well.top)==(4720,10120)
    assert sorted((p.bbox().bottom,p.bbox().top) for p in (raw(invcell,(68,20))&edge).each())==[(-280,280),(8120,8680)]
    plan=native_plan(native,out)
    assert len(plan)==12
    cells=[]
    for width in [30,60,120,240,480,840,1500]:
        tap=width==1500
        name='research_7t_'+('tap_' if tap else 'fill_')+str(width)
        l=k.Layout()
        l.dbu=layout.dbu
        cell=l.create_cell(name)
        def draw(pair,coords):
            cell.shapes(l.layer(*pair)).insert(k.Box(*coords))
        w=width*4
        draw((81,12),(0,0,w,8400))
        draw((64,20),(0,well.bottom,w,well.top))
        for y,net in [(0,'VSS'),(8400,'VDD')]:
            draw((68,20),(0,y-280,w,y+280))
            cell.shapes(l.layer(68,5)).insert(k.Text(net,k.Trans(w//2,y)))
        if tap:
            for layer,dt,*coords,net in plan:
                draw((int(layer),int(dt)),[int(v)*4 for v in coords])
        gds=out/(name+'.gds')
        l.write(str(gds))
        cells.append(dict(master=name,role='well_tap' if tap else 'filler',widthNm=width,gds=ref(gds)))
    context=k.Layout()
    context.dbu=layout.dbu
    top=context.create_cell('research_7t_support_row')
    x=0
    def add(source,suffix=''):
        nonlocal x
        for layer in source.layout().layer_indices():
            target=top.shapes(context.layer(source.layout().get_info(layer)))
            for shape in source.shapes(layer).each():
                if shape.is_text():
                    t=shape.text
                    if t.string in ('A','Y'):
                        t.string+=suffix
                    target.insert(t.transformed(k.Trans(x,0)))
                else:
                    target.insert(shape,k.Trans(x,0))
        x+=raw(source,(81,12)).bbox().width()
    add(invcell,'1')
    for c in cells:
        l=k.Layout()
        l.read(str(checked(c['gds'])))
        add(l.top_cell())
    add(invcell,'2')
    gds=out/'context.gds'
    context.write(str(gds))
    cdl=out/'context.cdl'
    base=spice.read_text().splitlines()
    # Emit the two independently named inverter schematics, preserving all transistor parameters.
    body=[line for line in base if line.startswith('X')]
    assert len(body)==2
    lines=['.SUBCKT research_7t_support_row A1 Y1 A2 Y2 VDD VSS']
    for suffix in ('1','2'):
        for line in body:
            tokens=line.split()
            tokens[0]+=suffix
            tokens[1:5]=[s+suffix if s in ('Y','A') else s for s in tokens[1:5]]
            lines.append(' '.join(tokens))
    from pv_sky130 import reference
    cdl.write_text(reference('\n'.join(lines+['.ENDS research_7t_support_row','']),'research_7t_support_row',1))
    (out/'generation.json').write_text(json.dumps(dict(cells=cells,context=ref(gds),cdl=ref(cdl),
        neighbor=inv['gds'],sourceSpice=ref(spice),nativePlan=ref(out/'plan.txt'),eligible=False),indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('manifest','native','spice','out'): parser.add_argument(key,type=Path)
    args=parser.parse_args()
    generate(*(v.resolve() for v in vars(args).values()))
