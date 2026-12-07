"""Independently check every routed signal shape against the sampled cell boundary."""
from collections import Counter
from pathlib import Path
from m02_7t_latch_assembly_v1 import ref, put
import json


def inspect(work):
    import odb
    from paired_physical_flow_v1 import _collect_final
    plan=json.loads((work/'plan.json').read_text())
    db=odb.dbDatabase.create()
    odb.read_db(db,str(work/'routed.odb'))
    block=db.getChip().getBlock()
    if block.getDbUnitsPerMicron()!=1000 or block.getName()!=plan['cell']:
        raise ValueError('Unexpected routed database units or design')
    nets={n.getName() for n in block.getNets() if n.getWire() is not None}
    if nets!=set(plan['nets'])-{'VDD','VSS'}:
        raise ValueError('Routed signals differ from the cell plan')
    shapes=_collect_final(block,odb)['regularWires']
    left,bottom,right,top=plan['parentBoundsNm']
    outside=[]
    for item in shapes:
        x1,y1,x2,y2=item['box']
        if x1<left or y1<bottom or x2>right or y2>top:
            outside.append(item)
    result=dict(plan=ref(work/'plan.json'),database=ref(work/'routed.odb'),signals=sorted(nets),
                shapeCounts=dict(Counter(item['layer'] for item in shapes)),outside=outside,
                parentBoundsNm=plan['parentBoundsNm'])
    put(work/'wire-bounds.json',result)
    return result


def verify(work,router,run):
    module=Path(__file__).resolve()
    script=work/'check-wire-bounds.py'
    script.write_text(f'import sys\nfrom pathlib import Path\nsys.path.insert(0,{str(module.parent)!r})\n'
                      f'from {module.stem} import inspect\ninspect(Path({str(work)!r}))\n')
    run(work,'check-wire-bounds',[str(router),'-python','-exit',str(script)],60)
    return json.loads((work/'wire-bounds.json').read_text())
