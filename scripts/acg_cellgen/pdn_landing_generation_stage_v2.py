"""One bounded, scheduler-authorized placed-design PDN diagnostic.

Not executable until a source-bound request and resource authorization exist.
The stage writes only a fresh output directory and never claims qualification.
"""
import hashlib,json,sys,re,os,time
from decimal import Decimal
from pathlib import Path
import checked_tcl_eval_v1
import pdn_landing_typed_pg_v2, pdn_landing_odb_v1, pdn_landing_planner_v1, pdn_landing_readback_v5, pdn_landing_stage_policy_v4, pdn_landing_audit_v1, pdn_landing_pg_graph_v2, common_site_pdn, pdn_landing_obstructions_v2
from pdn_landing_odb_v1 import collect,apply_ledger,rect
from pdn_landing_planner_v1 import plan,LAYERS
from pdn_landing_readback_v5 import verify
from pdn_landing_stage_policy_v4 import stripe_commands,candidates,placed_rails,screen_stripes,geometry_inventory_diff,require_pdn_inventory_diff,planned_edge_extensions,screen_edge_extensions,filter_edge_extensions
from checked_tcl_eval_v1 import evaluate as tcl

SPACING={'met1':140,'met2':140,'met3':300,'met4':300,'via':170,'via2':200,'via3':200}
VIA_NAMES=('M1M2_PR','M2M3_PR','M3M4_PR')
def digest(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def validate(req):
 if req.get('schema')!='acg.placed-pdn-stage.v1' or req.get('eligibleForFlow') is not False: raise ValueError('request scope')
 refs=req.get('bindings')
 if not isinstance(refs,dict) or not refs: raise ValueError('missing bindings')
 for p,h in refs.items():
  if not Path(p).is_absolute() or digest(p)!=h: raise ValueError('binding changed: '+p)
 for module in (checked_tcl_eval_v1,pdn_landing_typed_pg_v2,pdn_landing_odb_v1,pdn_landing_planner_v1,pdn_landing_readback_v5,pdn_landing_stage_policy_v4,pdn_landing_audit_v1,pdn_landing_pg_graph_v2,common_site_pdn,pdn_landing_obstructions_v2):
  if str(Path(module.__file__).resolve()) not in refs: raise ValueError('unbound imported module '+module.__name__)
 for k in ('inputOdb','outputDir'):
  p=req.get(k)
  if not isinstance(p,str) or not Path(p).is_absolute() or any(c in p for c in '{}\n\r'): raise ValueError('invalid path')
 if req['inputOdb'] not in refs: raise ValueError('input ODB is not bound')
 if req.get('technologyPath') not in refs or req.get('technologyDigest') != refs[req['technologyPath']]: raise ValueError('technology is not bound')
 if req['technologyDigest'] not in {'8d12b8f1a18a097083c7f556dd3785417ada54f5be1e350803b011d62c647cc2','8e99b4e8b016db0713029ebcae6b2cc2aedd9c2c49682e2f23521dd0b1a2085e'}: raise ValueError('unsupported technology policy')
 if type(req.get('maxCandidates')) is not int or req['maxCandidates']<=0 or req['maxCandidates']>250000: raise ValueError('candidate bound')

def source_via(text,name):
 match=re.search(r'^VIA '+re.escape(name)+r' DEFAULT\s*$(.*?)^END '+re.escape(name)+r'\s*$',text,re.M|re.S)
 if not match: raise ValueError('missing source via '+name)
 entries=re.findall(r'LAYER\s+(\w+)\s*;\s*RECT\s+([^;]+);',match.group(1))
 if len(entries)!=3: raise ValueError('unsupported source via '+name)
 out=[]
 for layer,coords in entries:
  vals=[Decimal(x)*1000 for x in coords.split()]
  if len(vals)!=4 or any(x!=x.to_integral_value() for x in vals): raise ValueError('nonintegral source via')
  out.append((layer,tuple(int(x) for x in vals)))
 return sorted(out)

def template(tech, source):
 result=[]
 for name in VIA_NAMES:
  v=tech.findVia(name)
  if not v: raise ValueError('missing via '+name)
  native=[rect(b) for b in v.getBoxes()]
  if sorted(native)!=source_via(source,name): raise ValueError('placed ODB via differs from bound tech LEF '+name)
  for layer,z in native:
   if layer not in LAYERS: raise ValueError('unexpected via layer')
   result.append({'layer':layer,'box':list(z),'purpose':name})
 result.append({'layer':'met3','box':[-365,-165,365,165],'purpose':'area-patch'})
 return result

def main(request_path):
 from openroad import Tech, Design
 import odb
 request_path=Path(request_path); req=json.loads(request_path.read_text()); validate(req)
 out=Path(req['outputDir']); out.mkdir(parents=True,exist_ok=False)
 start=time.monotonic()
 def mark(name):
  with (out/'phase-times.jsonl').open('a') as f:f.write(json.dumps({'phase':name,'elapsedSeconds':time.monotonic()-start})+'\n')
 mark('start')
 tech=Tech(); design=Design(tech); tcl(design,'read_db {'+req['inputOdb']+'}')
 db=tech.getDB(); block=design.getBlock(); technology=db.getTech()
 if technology.getDbUnitsPerMicron()!=1000 or technology.getManufacturingGrid()!=5: raise ValueError('fixture units/grid mismatch')
 initial=collect(block,{'VDD':'POWER','VSS':'GROUND'},odb);mark('initial_collected')
 geometry=placed_rails(initial['placements'],initial['seeds'],technology.getManufacturingGrid())
 rail=dict(geometry['rail'],heightDbu=geometry['site']['heightDbu'])
 if rail['widthDbu'] < technology.findLayer('met1').getWidth(): raise ValueError('rail below technology minimum')
 if any(w['net'] in ('VDD','VSS') for w in initial['wires']): raise ValueError('existing supply routing unsupported')
 # pdngen operates on an already placed, PG-connected ODB, same policy for either branch.
 commands=stripe_commands(rail,1000)
 temporary=pdn_landing_obstructions_v2.create(block,technology,odb,initial['obstacles'])
 try:
  for command in commands:tcl(design,command)
 finally:
  pdn_landing_obstructions_v2.remove(odb,temporary)
 mark('pdngen')
 striped=collect(block,{'VDD':'POWER','VSS':'GROUND'},odb)
 mark('striped_collected');diff=geometry_inventory_diff(initial,striped)
 (out/'inventory-diff.json').write_text(json.dumps(diff,indent=2)+'\n')
 tcl(design,'write_db {'+str(out/'striped-checkpoint.odb')+'}')
 require_pdn_inventory_diff(diff,striped['wires'])
 screen_stripes(striped['wires'],striped['obstacles']+initial['wires'],dict(SPACING,via4=800,met5=1600))
 extensions=planned_edge_extensions(striped['wires'],initial['seeds'])
 (out/'edge-candidates.json').write_text(json.dumps(extensions,indent=2)+'\n')
 def operand_hash(records):
  h=hashlib.sha256()
  for record in records:h.update(json.dumps(record,sort_keys=True,separators=(',',':')).encode()+b'\n')
  return {'count':len(records),'sha256':h.hexdigest()}
 (out/'edge-operands-digest.json').write_text(json.dumps({'stripedWires':operand_hash(striped['wires']),'stripedObstacles':operand_hash(striped['obstacles']),'initialWires':operand_hash(initial['wires']),'initialSeeds':operand_hash(initial['seeds'])},indent=2)+'\n')
 extensions,rejected=filter_edge_extensions(extensions,striped['wires'],striped['obstacles']+initial['wires'],dict(SPACING,via4=800,met5=1600))
 (out/'rejected-stripe-extensions.json').write_text(json.dumps(rejected,indent=2)+'\n')
 screen_edge_extensions(extensions,striped['wires'],striped['obstacles']+initial['wires'],dict(SPACING,via4=800,met5=1600))
 (out/'stripe-extensions.json').write_text(json.dumps(extensions,indent=2)+'\n')
 for e in extensions:
  net=block.findNet(e['net']);layer=technology.findLayer('met4');wire=odb.dbSWire_create(net,'ROUTED')
  if not wire or not odb.dbSBox_create(wire,layer,*e['box'],'STRIPE'):raise ValueError('extension insertion failed')
 striped=collect(block,{'VDD':'POWER','VSS':'GROUND'},odb)
 mark('extensions_collected');stripes=[x for x in striped['wires'] if x['layer']=='met4' and x['net'] in ('VDD','VSS')]
 rails=[x for x in striped['wires'] if x['layer']=='met1' and x['net'] in ('VDD','VSS')]
 if not stripes or not rails: raise ValueError('pdngen missing rails or stripes')
 reqplan={'schema':'acg.pdn-landing-planner.v1','placementStatus':'PLACED','geometryDigest':req['bindings'][req['inputOdb']],
  'technologyDigest':req['technologyDigest'],'nets':['VDD','VSS'],'spacing':SPACING,'template':template(technology,Path(req['technologyPath']).read_text()),
  'obstacles':[x for x in striped['obstacles']+striped['wires'] if x['layer'] in LAYERS+('mcon',)],
  'seeds':rails,'stripes':stripes,'candidates':candidates(rails,stripes,5,req['maxCandidates']),
  'minMet3RectArea':240900,'endpointMinOverlap':140}
 mark('candidates_ready');ledger=plan(reqplan); (out/'ledger.json').write_text(json.dumps(ledger,indent=2)+'\n')
 if ledger['netsWithoutSelection']: raise ValueError('no local stack for both supplies')
 mark('ledger_ready');apply_ledger(block,technology,odb,ledger,{'VDD':'POWER','VSS':'GROUND'});mark('ledger_applied')
 odb_path=out/'candidate.odb'; tcl(design,'write_db {'+str(odb_path)+'}');mark('candidate_saved')
 # Explicit checkpoint only. A separately bound readback performs the original
 # serialized union, inventory, obstacle, and complete PG graph gates.
 validate(req)
 names=('striped-checkpoint.odb','candidate.odb','ledger.json','stripe-extensions.json','edge-candidates.json','rejected-stripe-extensions.json','edge-operands-digest.json','inventory-diff.json','phase-times.jsonl')
 records={str(out/name):digest(out/name) for name in names}
 result={'schema':'acg.placed-pdn-generation-result.v1','status':'CHECKPOINT_ONLY','diagnosticOnly':True,'eligibleForFlow':False,'requestSha256':digest(request_path),'candidateOdbSha256':records[str(odb_path)],'artifacts':records,'limitations':['serialized readback and PG graph not yet performed','not DRC/LVS','not IR or reliability']}
 (out/'generation-result.json').write_text(json.dumps(result,indent=2)+'\n')
def request_from_environment(env):
 p=env.get('ACG_PDN_REQUEST'); h=env.get('ACG_PDN_REQUEST_SHA256')
 if not p or not Path(p).is_absolute() or not h or digest(p)!=h: raise ValueError('request environment mismatch')
 return p
if __name__=='__main__':
 main(request_from_environment(os.environ))
