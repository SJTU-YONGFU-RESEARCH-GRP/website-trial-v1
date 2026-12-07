"""OpenROAD Python diagnostic for a spatial fanout split on an internal signal net."""
import json
import os
import sys
from pathlib import Path
import openroad
import odb

sys.path.insert(0,str(Path(__file__).resolve().parent))
from m02_place_repair_buffers import place
from m02_ibex_finish_from_floorplan import checked, ref, save


def partition(pins, limit):
    if len(pins) <= limit:
        return [pins]
    axis = max((0,1),key=lambda i:max(p[i] for p in pins)-min(p[i] for p in pins))
    ordered = sorted(pins,key=lambda p:(p[axis],p[1-axis],p[2],p[3]))
    mid = len(ordered)//2
    return partition(ordered[:mid],limit) + partition(ordered[mid:],limit)


def probe(source,out,name,limit):
    receipt = json.loads(source.read_text())
    db = checked(receipt['database'])
    spec, = [arg.split('=',1)[1] for arg in receipt['command'] if arg.startswith('MIN_BUF_CELL_AND_PORTS=')]
    master_name, a, y = spec.split()
    tech = openroad.Tech()
    design = openroad.Design(tech)
    design.readDb(str(db))
    block = design.getBlock()
    net = block.findNet(name)
    if limit < 1 or net is None or net.getSigType() != 'SIGNAL' or net.getBTerms():
        raise ValueError('Expected internal signal net')
    pins, drivers = [], []
    for term in net.getITerms():
        inst, port = term.getInst(),term.getMTerm()
        if port.getIoType()=='OUTPUT':
            drivers.append((inst.getName(),port.getName()))
        elif port.getIoType()=='INPUT':
            pins.append((*inst.getLocation(),inst.getName(),port.getName()))
        else:
            raise ValueError('Unsupported terminal direction')
    driver, = drivers
    groups = partition(pins,limit)
    if not 2 <= len(groups) <= max(2, limit):
        raise ValueError('Expected single-level split')
    master = tech.getDB().findMaster(master_name)
    row = block.getRows()[0]
    origin, pitch = row.getOrigin()[0], row.getSpacing()
    branches = {}
    for i, group in enumerate(groups):
        label = 'm02_split_buf_'+str(i)
        if block.findNet(label) or block.findInst(label):
            raise ValueError('Diagnostic name already used')
        buf = odb.dbInst_create(block,master,label)
        branch = odb.dbNet_create(block,label)
        buf.findITerm(a).connect(net)
        buf.findITerm(y).connect(branch)
        for pg in ('VDD','VSS'):
            buf.findITerm(pg).connect(block.findNet(pg))
        for _,_,instance,pin in group:
            block.findInst(instance).findITerm(pin).connect(branch)
        cx = sum(p[0] for p in group)//len(group)
        cy = sum(p[1] for p in group)//len(group)
        if limit == 1:
            # Break each point-to-point wire between its driver and receiver.
            dx, dy = block.findInst(driver[0]).getLocation()
            cx, cy = (cx+dx)//2, (cy+dy)//2
        buf.setLocation(origin+((cx-origin)//pitch)*pitch+1,cy)
        buf.setPlacementStatus('PLACED')
        branches[label] = [(p[2],p[3]) for p in group]
    moves,_ = place(block)
    if {m[0] for m in moves} != set(branches):
        raise ValueError('Unexpected placement changes')
    if str(design.evalTclString('catch {check_placement -verbose} m02_reason'))!='0':
        raise ValueError(design.evalTclString('set m02_reason'))
    candidate = out/'split.odb'
    out.mkdir(parents=True,exist_ok=True)
    if candidate.exists():
        raise ValueError('Choose a fresh diagnostic directory')
    design.writeDb(str(candidate))
    second_tech = openroad.Tech()
    second = openroad.Design(second_tech)
    second.readDb(str(candidate))
    saved = second.getBlock()
    def terminals(label):
        return {(t.getInst().getName(),t.getMTerm().getName()) for t in saved.findNet(label).getITerms()}
    assert terminals(name)=={driver}|{(label,a) for label in branches}
    for label,receivers in branches.items():
        assert terminals(label)==set(receivers)|{(label,y)}
        buf = saved.findInst(label)
        assert buf.getMaster().getName()==master_name
        for pg in ('VDD','VSS'):
            assert buf.findITerm(pg).getNet().getName()==pg
    save(out/'connectivity.json',dict(source=ref(source),database=ref(db),candidate=ref(candidate),
         script=ref(Path(__file__).resolve()),net=name,buffer=spec,originalSinks=len(pins),branches=branches,
         branchLimit=limit,placementChecked=True,scope='Placement and connectivity only'))


if __name__=='__main__':
    probe(Path(os.environ['M02_SOURCE']),Path(os.environ['M02_OUTPUT']),os.environ['M02_NET'],int(os.environ['M02_BRANCH_LIMIT']))
