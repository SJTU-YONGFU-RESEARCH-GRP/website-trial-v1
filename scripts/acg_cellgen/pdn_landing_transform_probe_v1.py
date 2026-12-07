"""Read-only OpenDB binding diagnosis against exact v5 placed reference."""
from openroad import Tech,Design
import odb
from pathlib import Path
import hashlib
p=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-ibex-physical-placement-preparation-v1/v5-window28-reference-attempt1/native/stage/placed.odb')
assert hashlib.sha256(p.read_bytes()).hexdigest()=='2625b7e3064b86bba788081aefb271a08c9df987822d99420faa00833f118d95'
t=Tech(); d=Design(t);d.readDb(str(p)); block=d.getBlock()
for inst in block.getInsts():
 obs=list(inst.getMaster().getObstructions())
 if obs:
  x=obs[0];tr=inst.getTransform(); print('instance',inst.getName(),'origin',inst.getOrigin(),'location',inst.getLocation(),'orient',inst.getOrient());print('transform',str(tr),'offset',tr.getOffset());print('box',x.xMin(),x.yMin(),x.xMax(),x.yMax())
  for name,fn in [('Rect',lambda:odb.Rect(x.xMin(),x.yMin(),x.xMax(),x.yMax())),('Point',lambda:odb.Point(x.xMin(),x.yMin())),('box',lambda:x.getBox())]:
   try:
    r=fn();print(name,'type',type(r),'repr',repr(r));print(name,'apply',tr.apply(r),'result',r)
   except Exception as e:print(name,'ERROR',repr(e))
  break
else:raise ValueError('no obstruction found')
