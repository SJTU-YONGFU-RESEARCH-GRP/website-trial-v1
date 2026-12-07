"""Produce 7T LEF macros only after independent checked R0 context DRC/LVS."""
import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as X
import klayout.db as k
from m02_7t_support_layout import ref,checked


def publish(root):
    gen=json.loads((root/'generation.json').read_text())
    for name in ('context','cdl','neighbor','sourceSpice','nativePlan'):
        checked(gen[name])
    drc=[]
    for deck in ('sky130A_mr.drc','feol.lydrc'):
        report=root/(deck+'.xml')
        tree=X.parse(report)
        if tree.findtext('top-cell') != 'research_7t_support_row' or not tree.findall('./categories/category'):
            raise ValueError('Wrong top or no enabled DRC categories: ' + deck)
        assert tree.find('items') is not None and not tree.findall('.//items/item')
        drc.append(dict(markerCount=0,report=ref(report)))
    assert 'Congratulations! Netlists match.' in (root/'context.log').read_text()
    db=k.LayoutVsSchematic()
    db.read(str(root/'context.lvsdb'))
    c=db.netlist().top_circuit()
    assert c.name=='research_7t_support_row'
    assert {p.name() for p in c.each_pin()}=={'A1','Y1','A2','Y2','VDD','VSS'}
    fets=list(c.each_device())
    assert len(fets)==4
    for suffix in ('1','2'):
        for pol,rail,width in [('pfet','VDD',1),('nfet','VSS',0.65)]:
            f,=[d for d in fets if pol in d.device_class().name and d.net_for_terminal('G').name=='A'+suffix]
            assert f.net_for_terminal('B').name==rail
            assert {f.net_for_terminal(s).name for s in ('S','D')}=={rail,'Y'+suffix}
            assert abs(f.parameter('W')-width)<1e-7
    cells=gen['cells']
    def um(v):return format(v/4000,'.6f').rstrip('0').rstrip('.') or '0'
    def rect(b):
        return '      RECT '+' '.join(um(v) for v in (b.left,b.bottom,b.right,b.top))+' ;'
    for item in cells:
        layout=k.Layout()
        layout.read(str(checked(item['gds'])))
        cell=layout.top_cell()
        assert layout.dbu==0.00025 and cell.name==item['master']
        def reg(pair):return k.Region(cell.begin_shapes_rec(layout.layer(*pair))).merged()
        name=cell.name; w=item['widthNm']*4; h=8400
        assert reg((81,12)).bbox()==k.Box(0,0,w,h)
        role=item['role']
        macro=[f'MACRO {name}','  CLASS CORE '+('WELLTAP' if role=='well_tap' else 'SPACER')+' ;',
               '  ORIGIN 0 0 ;',f'  SIZE {um(w)} BY 2.1 ;','  SITE acg_sky130_research_w30_h2100 ;',
               f'  PROPERTY ACG_SUPPORT_ROLE "{role}" ;','  PROPERTY ACG_RAILS "VDD,VSS,met1" ;']
        total=k.Region()
        for net,use,y in [('VDD','POWER',h),('VSS','GROUND',0)]:
            rail=k.Box(0,y-280,w,y+280)
            metal=reg((68,20)).interacting(k.Region(rail))
            assert (k.Region(rail)-metal).is_empty()
            macro+=[f'  PIN {net}','    DIRECTION INOUT ;',f'    USE {use} ;','    PORT','      LAYER met1 ;',rect(rail)]
            for poly in (metal-k.Region(rail)).decompose_trapezoids_to_region().each():
                assert poly.is_box()
                macro.append(rect(poly.bbox()))
            macro+=['    END',f'  END {net}']
            total+=metal
        assert (total^reg((68,20))).is_empty()
        if role=='well_tap':
            macro.append('  OBS')
            for pair,layer in [((67,20),'li1'),((67,44),'mcon')]:
                macro.append('    LAYER '+layer+' ;')
                for poly in reg(pair).each():
                    assert poly.is_box()
                    macro.append(rect(poly.bbox()))
            macro.append('  END')
        macro.append('END '+name)
        lef=root/(name+'.lef')
        lef.write_text('\n'.join(macro)+'\n')
        item['lef']=ref(lef)
    proof=dict(bindings=cells,context=gen['context'],cdl=gen['cdl'],drc=drc,lvs=ref(root/'context.lvsdb'),
               scope='R0 INV, six consecutive fillers, tap and INV. One adjacency sequence only.',eligible=False)
    (root/'scope.json').write_text(json.dumps(proof,indent=2)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    publish(p.parse_args().work.resolve())
