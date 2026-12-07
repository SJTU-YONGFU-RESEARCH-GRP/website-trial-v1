"""Fail-closed saved access point gate for an authenticated detailed-route ODB.

Execute inside the same OpenROAD interpreter after restore and PRE hook.  An
exact serialized before/after check intentionally rejects even harmless DB
changes; it never promotes a route or grants execution authority.
"""
import hashlib
import json
from pathlib import Path

SCHEMA = 'acg.saved-ap-detail-guard.v1'

def sha(path):
 h=hashlib.sha256()
 with open(path,'rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
 return h.hexdigest()

def split_action(action):
 lines=action.splitlines(keepends=True)
 reads=[i for i,x in enumerate(lines) if x.startswith('read_db ')]
 hooks=[i for i,x in enumerate(lines) if x.strip()=='source_step_tcl PRE DETAIL_ROUTE']
 markers=[i for i,x in enumerate(lines) if x.strip()=='log_cmd detailed_route {*}$all_args']
 if len(reads)!=1 or len(hooks)!=1 or len(markers)!=1 or not reads[0]<hooks[0]<markers[0]:
  raise ValueError('unsupported route action structure')
 if any('detailed_route' in x and not x.lstrip().startswith('#') for x in lines[:hooks[0]+1]):
  raise ValueError('early detailed route invocation')
 # No router executes before the gate; no restore/hook executes after it.
 return ''.join(lines[:reads[0]+1]), ''.join(lines[reads[0]+1:hooks[0]+1]), ''.join(lines[hooks[0]+1:])

def with_cache(action):
 marker='  log_cmd detailed_route {*}$all_args'
 if action.count(marker)!=1: raise ValueError('unexpected detailed route invocation')
 # The guard is entered before this remaining portion is evaluated.
 return action.replace(marker,'  set all_args [concat $all_args {-no_pin_access}]\n'+marker,1)

def inventory(block):
 counts={'connectedSignalITerms':0,'missingPreferredITerms':0,'connectedSignalBPins':0,'missingBPins':0}
 for inst in block.getInsts():
  for term in inst.getITerms():
   if term.getNet() and str(term.getMTerm().getSigType()) not in ('POWER','GROUND'):
    counts['connectedSignalITerms']+=1
    if not list(term.getPrefAccessPoints()): counts['missingPreferredITerms']+=1
 for term in block.getBTerms():
  net=term.getNet()
  if net and str(net.getSigType()) not in ('POWER','GROUND'):
   pins=list(term.getBPins())
   if not pins: raise ValueError('connected signal BTerm has no BPin')
   for pin in pins:
    counts['connectedSignalBPins']+=1
    if not list(pin.getAccessPoints()): counts['missingBPins']+=1
 return counts

def validate(counts):
 keys={'connectedSignalITerms','missingPreferredITerms','connectedSignalBPins','missingBPins'}
 if set(counts)!=keys or any(type(counts[k]) is not int or counts[k]<0 for k in keys):raise ValueError('invalid actual AP counts')
 if not counts['connectedSignalITerms'] or counts['missingPreferredITerms'] or counts['missingBPins']:
  raise ValueError('incomplete actual signal access points')
 return counts

def unchanged(before,after):
 if sha(before)!=sha(after):raise ValueError('restore or pre-route hook changed serialized ODB')

def run(design,action,checkpoint_ref,before,after,evaluate,write_db):
 checkpoint=Path(checkpoint_ref['path'])
 if sha(checkpoint)!=checkpoint_ref['sha256']:raise ValueError('stale global checkpoint')
 first,restore,remaining=split_action(action)
 from physical_continuation_sdc_v1 import quote
 if [x for x in first.splitlines() if x.startswith('read_db ')] != ['read_db '+quote(checkpoint)]:
  raise ValueError('action reads a different global checkpoint')
 # The caller must independently authenticate the compiled action and checkpoint
 # against the actual successful same-branch global execution before invoking us.
 evaluate(design,first)
 write_db(design.getDb(),str(before))
 evaluate(design,restore)
 write_db(design.getDb(),str(after))
 unchanged(before,after)
 counts=validate(inventory(design.getDb().getChip().getBlock()))
 print('ACG_SAVED_AP_GATE_V1 '+json.dumps(counts,sort_keys=True),flush=True)
 evaluate(design,with_cache(remaining))
 return counts
