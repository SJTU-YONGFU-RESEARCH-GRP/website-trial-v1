"""Select one of the existing native access points per signal pin for a directed routing test."""
import json
import os
from pathlib import Path
import odb

directory=Path.cwd()
targets=json.loads(os.environ['M02_PIN_TARGETS'])
db=odb.dbDatabase.create()
odb.read_db(db,str(directory/'global.odb'))
block=db.getChip().getBlock()
inst,=block.getInsts()
assert inst.getName()=='u_cell' and set(targets)=={t.getMTerm().getName() for t in inst.getITerms() if t.getSigType()=='SIGNAL'}
before={}
for term in inst.getITerms():
    name=term.getMTerm().getName()
    if name not in targets: continue
    pin,=term.getMTerm().getMPins()
    candidates=[ap for ap in block.getAccessPoints() if ap.getMPin()==pin]
    before[name]=[list(ap.getPoint()) for ap in candidates]
    chosen,=[ap for ap in candidates if list(ap.getPoint())==targets[name] and ap.getLayer().getName()=='met1']
    term.clearPrefAccessPoints()
    for ap in candidates:
        if ap.getId()!=chosen.getId(): odb.dbAccessPoint.destroy(ap)
    term.setAccessPoint(pin,chosen)
odb.write_db(db,str(directory/'selected.odb'))
(directory/'native-selection.json').write_text(json.dumps(dict(native=before,selected=targets),indent=2)+'\n')
