"""KLayout macro. Join two verified inverter layouts on met3, preserving their external pins."""
from collections import deque
import json
import os
from pathlib import Path
import pya

root = Path(os.environ['M02_BUFFER_PAIR'])
plan = json.loads((root/'assembly.json').read_text())
layout = pya.Layout()
layout.read(plan['gds']['path'])
parent = layout.top_cell()
assert parent.name == plan['sourceMaster'] and not parent.child_instances()
top = layout.create_cell(plan['master'])
unit = lambda um: round(um/layout.dbu)
width,height = plan['sizeDbu']
pitch = plan['pitchDbu']
label = layout.layer(68,5)
boundary = layout.layer(81,12)
pins = {s.text.string:pya.Point(s.text.trans.disp.x,s.text.trans.disp.y) for s in parent.shapes(label).each()}
assert set(pins)=={'A','Y','VSS','VDD'}

# Follow real vias from each labelled pin to the metal-3 conductors.
polys = {i:list(pya.Region(parent.shapes(layout.layer(i,20))).merged().each()) for i in range(68,72)}
edges = {}
for i in range(68,71):
    for via in parent.shapes(layout.layer(i,44)).each():
        keys=[(layer,j) for layer in (i,i+1) for j,p in enumerate(polys[layer]) if p.inside(via.bbox().center())]
        a,b=keys
        edges.setdefault(a,set()).add(b)
        edges.setdefault(b,set()).add(a)

def net(pin,metal):
    start,=[(68,j) for j,p in enumerate(polys[68]) if p.inside(pins[pin])]
    pending=[start]
    seen={start}
    while pending:
        for key in edges.get(pending.pop(),set())-seen:
            seen.add(key)
            pending.append(key)
    return {j for layer,j in seen if layer==metal}

for n,shift in enumerate((0,pitch)):
    move=pya.Trans(shift,0)
    for layer in layout.layer_indices():
        if layer==boundary: continue
        for shape in parent.shapes(layer).each():
            if shape.is_text() and shape.text.string in pins:
                if shape.text.string not in ({'A','VSS','VDD'} if n==0 else {'Y'}): continue
            top.shapes(layer).insert(shape).transform(move)
top.shapes(boundary).insert(pya.Box(0,0,pitch+width,height))
for rail in ('VDD','VSS'):
    y=pins[rail].y
    strip=pya.Region(pya.Box(-width,y-1,2*width,y+1))
    span=(pya.Region(parent.shapes(layout.layer(68,20))) & strip).bbox()
    bridge=pya.Box(span.right-unit(.07),y-unit(.07),pitch+span.left+unit(.07),y+unit(.07))
    rail_shapes=top.shapes(layout.layer(68,20))
    if rail=='VDD':
        # The second inverter has a separate met1 signal immediately below the rail.
        # Cross the gap on met2, landing vias inside existing full-width supply metal.
        m1=pya.Region(rail_shapes).merged()
        m2=pya.Region(top.shapes(layout.layer(69,20))).merged()
        def landing(edge,direction):
            for offset in range(unit(.10),unit(3),unit(.005)):
                x=edge+direction*offset
                pad=pya.Box(x-unit(.19),y-unit(.17),x+unit(.19),y+unit(.17))
                old=pya.Region(pad)-m1
                safe=(old.sized(unit(.14)) & (m1-pya.Region([p for p in m1.each() if p.inside(pya.Point(x,y))]))).is_empty()
                if safe and any(p.inside(pya.Point(x,y)) for p in m1.each()) and (pya.Region(pad).sized(unit(.14)) & m2).is_empty():
                    return x,pad
            raise ValueError('Missing clear VDD via landing')
        left,lp=landing(span.right,-1)
        right,rp=landing(pitch+span.left,1)
        upper=pya.Box(left-unit(.19),y-unit(.17),right+unit(.19),y+unit(.17))
        if not (pya.Region(upper).sized(unit(.14)) & m2).is_empty(): raise ValueError('Obstructed VDD bridge')
        top.shapes(layout.layer(69,20)).insert(upper)
        for x,pad in [(left,lp),(right,rp)]:
            rail_shapes.insert(pad)
            h=unit(.075)
            top.shapes(layout.layer(68,44)).insert(pya.Box(x-h,y-h,x+h,y+h))
        continue
    rail_shapes.insert(bridge)
    joined=pya.Region(rail_shapes).merged()
    supply,=[poly for poly in joined.each() if poly.inside(bridge.center())]
    region=pya.Region(supply)
    repair=(region.sized(unit(.07)).sized(-unit(.07))-region) & pya.Region(bridge.enlarged(unit(.3)))
    for poly in repair.each(): rail_shapes.insert(poly)

half=unit(.20)
step=unit(.05)
ends={}
obstacles={}
blocks={}
for layer in (70,71):
    obstacles[layer]=pya.Region()
    for n,(pin,shift) in enumerate([('Y',0),('A',pitch)]):
        selected=net(pin,layer)
        ends[layer,n]=pya.Region()
        for j,p in enumerate(polys[layer]):
            target=ends[layer,n] if j in selected else obstacles[layer]
            target.insert(p.transformed(pya.Trans(shift,0)))
    blocks[layer]=list(obstacles[layer].sized(half+unit(.32)).each())

def points(region,layer):
    result=set()
    for poly in region.each():
        box=poly.bbox()
        for x in range((box.left//step)*step,box.right+1,step):
            for y in range((box.bottom//step)*step,box.top+1,step):
                if poly.inside(pya.Point(x,y)): result.add((x,y,layer))
    return result

def free(x,y,layer):
    p=pya.Point(x,y)
    return not any(poly.bbox().contains(p) and poly.inside(p) for poly in blocks[layer])

starts=set()
goals=set()
for layer in (70,71):
    starts.update(pos for pos in points(ends[layer,0].sized(-unit(.10)),layer) if free(*pos))
    goals.update(points(ends[layer,1].sized(-unit(.10)),layer))
prev=dict.fromkeys(sorted(starts))
queue=deque(prev)
while queue:
    pos=queue.popleft()
    if pos in goals: break
    x,y,layer=pos
    for nxt in ((x+step,y,layer),(x,y-step,layer),(x,y+step,layer),(x-step,y,layer),(x,y,141-layer)):
        a,b,k=nxt
        if (nxt not in prev and half<=a<=pitch+width-half and half<=b<=height-half and free(a,b,k)):
            prev[nxt]=pos
            queue.append(nxt)
else: raise ValueError('No legal link between inverter stages')
wires={70:pya.Region(),71:pya.Region()}
while prev[pos] is not None:
    x,y,layer=pos
    a,b,k=prev[pos]
    box=pya.Box(min(x,a)-half,min(y,b)-half,max(x,a)+half,max(y,b)+half)
    wires[layer].insert(box)
    if layer!=k:
        wires[k].insert(box)
        h=unit(.10)
        top.shapes(layout.layer(70,44)).insert(pya.Box(x-h,y-h,x+h,y+h))
    pos=(a,b,k)
for layer,wire in wires.items():
    joined=(wire+ends[layer,0]+ends[layer,1]).merged()
    repair=joined.sized(unit(.15)).sized(-unit(.15))-joined
    assert ((wire+repair).sized(unit(.30)) & obstacles[layer]).is_empty()
    for p in (wire+repair).merged().each(): top.shapes(layout.layer(layer,20)).insert(p)
layout.delete_cell(parent.cell_index())
opts=pya.SaveLayoutOptions()
opts.gds2_write_timestamps=False
layout.write(str(root/'cell.gds'),opts)
