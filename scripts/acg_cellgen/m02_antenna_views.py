"""Export the checked 9T diode's physical views from the KLayout LVS database."""
import argparse
import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree
import klayout.db as k


def ref(path):
    return {'path':str(path.resolve()),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def write(work):
    data=json.loads((work/'geometry.json').read_text())
    master=data['master']
    gds=work/'candidate.gds'
    assert ref(gds)==data['gds']
    decks=[work/'sky130A.lydrc.xml',work/'feol.lydrc.xml']
    for deck in decks:
        root=ElementTree.parse(deck)
        assert root.findtext('top-cell')==master and root.find('items') is not None and not root.findall('.//items/item')
    assert 'Congratulations! Netlists match.' in (work/'junction.log').read_text()
    db=k.LayoutVsSchematic()
    db.read(str(work/'junction.lvsdb'))
    circuit=db.netlist().top_circuit()
    assert circuit.name==master
    diode,=circuit.each_device()
    assert diode.device_class().name=='sky130_fd_pr__diode_pw2nd_05v5'
    assert [diode.net_for_terminal(t).name for t in ['A','C']]==['VSS','DIODE']
    assert abs(diode.parameter('A')-0.4347)<1e-7 and abs(diode.parameter('P')-2.64)<1e-7
    layout=k.Layout()
    layout.read(str(gds))
    top,=layout.top_cells()
    def geom(pair):
        return k.Region(top.begin_shapes_rec(layout.layer(*pair))).merged()
    def extracted(net,layer):
        return db.shapes_of_net(circuit.net_by_name(net),db.layer_by_name(layer),True).merged()
    assert (extracted('VDD','l5')^geom((64,20))).is_empty()
    nets=['DIODE','VDD','VSS']
    metals={net:extracted(net,'l13') for net in nets}
    assert ((metals['VDD']+metals['VSS']+metals['DIODE'])^geom((68,20))).is_empty()
    boundary=geom((81,12)).bbox()
    width,height=boundary.width(),boundary.height()
    dimensions={'research_9t_antenna_v3':(18360,10800),'research_7t_antenna_v1':(20280,8400)}
    assert layout.dbu==0.00025 and (boundary.left,boundary.bottom)==(0,0)
    assert (width,height)==dimensions[master]
    def um(value):
        return format(value/4000,'.6f').rstrip('0').rstrip('.') or '0'
    def rect(box):
        return '      RECT '+' '.join(map(um,(box.left,box.bottom,box.right,box.top)))+' ;'
    def boxes(region):
        result=[]
        for polygon in region.decompose_trapezoids_to_region().each():
            assert polygon.is_box()
            result.append(rect(polygon.bbox()))
        return result
    lines=[f'MACRO {master}','  CLASS CORE ANTENNACELL ;','  ORIGIN 0 0 ;',
           f'  SIZE {um(width)} BY {um(height)} ;',f'  SITE acg_sky130_research_w30_h{height//4} ;',
           '  PROPERTY ACG_SUPPORT_ROLE "antenna:DIODE" ;','  PROPERTY ACG_RAILS "VDD,VSS,met1" ;']
    for net,use in zip(nets,['SIGNAL','POWER','GROUND']):
        lines.extend([f'  PIN {net}','    DIRECTION '+('INPUT' if net=='DIODE' else 'INOUT')+' ;',f'    USE {use} ;'])
        if net=='DIODE':
            lines.append('    ANTENNADIFFAREA 0.4347 ;')
        lines+=['    PORT','      LAYER met1 ;']
        region=metals[net]
        if net!='DIODE':
            center=height if net=='VDD' else 0
            rail=k.Box(0,center-280,width,center+280)
            assert (k.Region(rail)-region).is_empty()
            lines.append(rect(rail))
            region=region-k.Region(rail)
        lines+=boxes(region)+['    END',f'  END {net}']
    lines.append('  OBS')
    for layer,name in [((67,20),'li1'),((67,44),'mcon')]:
        lines+=[f'    LAYER {name} ;']+boxes(geom(layer))
    lines+=['  END',f'END {master}']
    lef=work/'antenna-macro.lef'
    lef.write_text('\n'.join(lines)+'\n')
    lib=work/'antenna-cell.lib'
    lib.write_text(f'''  cell ({master}) {{
    area : {width*height*layout.dbu**2:.6f};
    pg_pin (VDD) {{ pg_type : primary_power; }}
    pg_pin (VSS) {{ pg_type : primary_ground; }}
    pin (DIODE) {{ direction : input; }}
  }}
''')
    proof=dict(master=master,gds=ref(gds),lef=ref(lef),liberty=ref(lib),drc=list(map(ref,decks)),
               extraction=ref(work/'junction.lvsdb'),junctionReference=ref(work/'junction.cdl'),eligible=False,
               scope='Standalone DRC, two-terminal diode LVS and independent well-to-VDD shape readback. Physical-only Liberty without characterized pin capacitance.')
    (work/'physical-views.json').write_text(json.dumps(proof,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('work',type=Path)
    write(parser.parse_args().work.resolve())
