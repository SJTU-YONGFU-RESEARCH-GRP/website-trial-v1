"""Compare an isolated row-ground width trial to the same placed research block."""
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import odb
import openroad

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_ibex_finish_from_floorplan import checked, ref
from m02_placed_rail_contacts import measure, bounds


def inspect(design, directory):
    contacts = measure(design.getBlock(),research=True)
    grids = {}
    for net in ('VDD','VSS'):
        errors = directory/(net+'.errors')
        code = design.evalTclString('catch {check_power_grid -net '+net+' -error_file {'+str(errors)+'}} message')
        message = design.evalTclString('set message')
        grids[net] = dict(code=str(code),message=str(message),
                          passed=str(code)=='0' and str(message)=='1',
                          errors=errors.read_text()[:1600] if errors.is_file() else '')
    return dict(contacts=contacts,grids=grids)


def narrow_row_rails(block, rail, inset, *, selected=None):
    if rail not in ('VSS', 'VDD') or not 0 < inset < 240 or block.getDbUnitsPerMicron() != 1000:
        raise ValueError('Invalid row rail width trial')
    changes = []
    for wire in block.findNet(rail).getSWires():
        for box in list(wire.getWires()):
            if box.isVia() or box.getTechLayer().getName()!='met1':
                continue
            a,b,A,B = bounds(box)
            if B-b!=480 or A-a<=B-b or (selected is not None and (a,b,A,B) not in selected):
                continue
            shape = odb.dbSBox_create(wire,box.getTechLayer(),a,b+inset,A,B-inset,box.getWireShapeType())
            if not shape or bounds(shape)!=(a,b+inset,A,B-inset):
                raise ValueError('Row rail replacement failed')
            odb.dbSBox_destroy(box)
            changes.append([a,b,A,B])
    if not changes:
        raise ValueError('No horizontal supply rails matched the checked input')
    if selected is not None and (len(changes)!=len(selected) or set(map(tuple,changes))!=selected):
        raise ValueError('Selected row rectangles do not uniquely match the database')
    return changes


def trial(source, output):
    receipt = json.loads(source.read_text())
    database = checked(receipt['database'])
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(database))
    block = design.getBlock()
    if block.getDbUnitsPerMicron()!=1000:
        raise ValueError('Width trial expects 1000 DBU per micron')
    hook = Path(__file__).with_name('m02_route_supply_completion.tcl').resolve()
    design.evalTclString('source {'+str(hook)+'}')
    result = dict(source=ref(source),database=receipt['database'],hook=ref(hook),widthsNm=[480,380])
    with TemporaryDirectory() as tmp:
        for name in ('baseline','candidate'):
            path = Path(tmp)/name
            path.mkdir()
            if name=='candidate':
                result['originalRowRectangles']=narrow_row_rails(block,'VSS',50)
            result[name]=inspect(design,path)
    output.write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':
    trial(Path(os.environ['M02_WIDTH_SOURCE']),Path(os.environ['M02_WIDTH_RESULT']))
