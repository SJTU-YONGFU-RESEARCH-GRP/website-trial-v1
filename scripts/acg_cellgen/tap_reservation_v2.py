"""Source-driven exploratory body-contact policy; no latchup/spacing qualification."""
import hashlib,json
from pathlib import Path
PREFIX='acg_reserved_tap_'
POLICY={'schemaVersion':'acg.source-driven-tap-reservation.v1','distanceUm':14,
 'phase':'physical-row-ordinal-checkerboard','pitch':'tap-width-floor-of-28um',
 'builtinProviders':'every-selected-master-has-authenticated-both-net-local-contacts',
 'externalProviders':'reserve-before-placement-locked-typed-PG-taps',
 'distanceQualification':False,'densityMetalFill':False}
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def provider_mode(catalog,masters):
 if catalog.get('schemaVersion')!='acg.master-local-body-contact-catalog.v1':raise ValueError('contact catalog schema')
 modes=[]
 for name in sorted(set(masters)):
  entry=catalog['masters'].get(name)
  if entry is None:raise ValueError('unknown contact master '+name)
  contacts=entry.get('contacts',[]);nets={c['net'] for c in contacts}
  if {'VDD','VSS'}<=nets:modes.append('builtin')
  elif not contacts and entry.get('localTapGeometryAbsent') is True:modes.append('external')
  else:raise ValueError('incomplete contact observation '+name)
 if not modes:raise ValueError('empty selected inventory')
 if len(set(modes))!=1:raise ValueError('mixed provider inventories need explicit coverage planning')
 return modes[0]
def reserve_plan(rows,master,dbu):
 if type(dbu) is not int or dbu<=0:raise ValueError('integer DBU required')
 w,h,sw=master['width'],master['height'],master['siteWidth']
 if any(type(x) is not int or x<=0 for x in (w,h,sw)) or w%sw:raise ValueError('tap dimensions/site')
 distance=14*dbu;pitch=w*((2*distance)//w)
 if pitch<2*w:raise ValueError('tap too wide for exploratory pitch')
 ledger=[];seen=set();seen_y=set()
 for index,row in enumerate(sorted(rows,key=lambda r:(r['bbox'][1],r['bbox'][0]))):
  x0,y0,x1,y1=row['bbox'];key=tuple(row['bbox'])
  if key in seen or row['orient']!='R0' or row['site']!=master['site'] or row['siteWidth']!=sw or y1-y0!=h:raise ValueError('unsupported row/site')
  if y0 in seen_y:raise ValueError('segmented same-y rows require unique physical-row phase policy')
  seen_y.add(y0);seen.add(key)
  # Same-row source pitch, with explicit ordinal staggering because all retained rows are R0.
  offset=pitch//2 if index%2==0 else 0
  offset=((offset+sw-1)//sw)*sw
  for x in range(x0+offset,x1-w+1,pitch):
   if (x-x0)%sw:raise ValueError('tap target off site')
   ledger.append(dict(name=PREFIX+str(len(ledger)),master=master['name'],bbox=[x,y0,x+w,y1],orient='R0',status='LOCKED',pg=master['pg']))
 if not ledger:raise ValueError('no legal tap targets')
 return dict(policy=POLICY,policyDigest=digest(POLICY),pitchDbu=pitch,insertions=ledger,
  achievedDistanceQualification=False,scope='Exploratory target-grid realization only; no full-body/latchup distance proof')
def signal_identity(block):
 result=[]
 for inst in block.getInsts():
  pins=[]
  for t in inst.getITerms():
   typ=str(t.getMTerm().getSigType())
   if typ not in ('POWER','GROUND'):
    pins.append((t.getMTerm().getName(),t.getNet().getName() if t.getNet() else None))
  if pins:result.append((inst.getName(),inst.getMaster().getName(),sorted(pins)))
 ports=sorted((t.getName(),str(t.getIoType()),str(t.getSigType()),t.getNet().getName() if t.getNet() else None) for t in block.getBTerms())
 return digest(dict(instances=sorted(result),ports=ports))
def native_master(database,name):
 m=database.findMaster(name)
 if m is None or m.getSite() is None or str(m.getType())!='CORE_WELLTAP':raise ValueError('actual well-tap master required')
 pg={}
 for term in m.getMTerms():
  typ=str(term.getSigType())
  if typ not in ('POWER','GROUND'):raise ValueError('tap has non-PG terminal')
  pg[term.getName()]='VDD' if typ=='POWER' else 'VSS'
 if set(pg.values())!={'VDD','VSS'}:raise ValueError('both tap supplies required')
 return dict(name=name,width=m.getWidth(),height=m.getHeight(),site=m.getSite().getName(),siteWidth=m.getSite().getWidth(),pg=pg)
def apply_reservation(block,database,plan):
 import odb
 before=signal_identity(block);names={i.getName() for i in block.getInsts()}
 for item in plan['insertions']:
  if item['name'] in names:raise ValueError('tap name collision')
  master=database.findMaster(item['master'])
  if native_master(database,item['master'])['pg']!=item['pg']:raise ValueError('tap master changed')
  inst=odb.dbInst.create(block,master,item['name'],True)
  if inst is None:raise ValueError('tap creation failed')
  inst.setOrient('R0');inst.setLocation(*item['bbox'][:2]);inst.setPlacementStatus('LOCKED')
  for term in inst.getITerms():
   net=block.findNet(item['pg'][term.getMTerm().getName()]);typ=str(term.getMTerm().getSigType())
   if net is None or str(net.getSigType())!=typ or not net.isSpecial():raise ValueError('typed supply net missing')
   term.connect(net)
 if signal_identity(block)!=before:raise ValueError('tap insertion changed signal netlist')
 return audit_reservation(block,plan)
def audit_reservation(block,plan):
 expected={r['name']:r for r in plan['insertions']};found={}
 for inst in block.getInsts():
  if not inst.getName().startswith(PREFIX):continue
  box=inst.getBBox();pins={t.getMTerm().getName():t.getNet().getName() if t.getNet() else None for t in inst.getITerms()}
  found[inst.getName()]=dict(name=inst.getName(),master=inst.getMaster().getName(),bbox=[box.xMin(),box.yMin(),box.xMax(),box.yMax()],orient=str(inst.getOrient()),status=str(inst.getPlacementStatus()),pg=pins)
 if found!=expected:raise ValueError('reserved tap geometry/status/PG differs')
 return dict(status='ACTUAL_RESERVATIONS_EXACT',count=len(found),ledgerDigest=digest(plan),distanceQualification=False)
def row_records(block):
 return [dict(bbox=[r.getBBox().xMin(),r.getBBox().yMin(),r.getBBox().xMax(),r.getBBox().yMax()],site=r.getSite().getName(),siteWidth=r.getSite().getWidth(),orient=str(r.getOrient())) for r in block.getRows()]
def prepare_native(block,database,catalog,selected,tap_master):
 mode=provider_mode(catalog,selected);before=signal_identity(block)
 if any(i.isFixed() for i in block.getInsts()):raise ValueError('unexpected existing fixed instance; explicit obstacle policy needed')
 report=dict(policy=POLICY,policyDigest=digest(POLICY),providerMode=mode,signalIdentityBefore=before,
  eligibleForPpa=False,bodyDistanceQualification=False)
 if mode=='external':
  plan=reserve_plan(row_records(block),native_master(database,tap_master),database.getTech().getDbUnitsPerMicron())
  report.update(plan=plan,audit=apply_reservation(block,database,plan))
 else:report.update(plan=None,audit=dict(status='AUTHENTICATED_BUILTIN_CONTACTS_ONLY',externalTaps=0))
 if signal_identity(block)!=before:raise ValueError('original signal identity changed')
 return report
