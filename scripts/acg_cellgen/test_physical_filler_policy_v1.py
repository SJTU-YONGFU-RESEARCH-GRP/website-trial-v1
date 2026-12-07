import hashlib,json
from pathlib import Path
import pytest
import physical_filler_policy_v1 as p

ROOT=Path('/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/flow/platforms/sky130hd')
PLAN=Path('/home/duhaochen/dtco-m2-inputs/paired-structural-cts-diagnostic-v1/tap-reservation-preparation-v1/actual-plan-v5/plan.json')
CAT=Path('/home/duhaochen/AI-Core-Workshop/evidence/acg-common-gds-superset-v1/revision-4-selected-support/catalog.json')
def ref(x): return {'path':str(x),'sha256':hashlib.sha256(x.read_bytes()).hexdigest()}
def actual(): return p.build(ref(PLAN),ref(CAT),ref(ROOT/'gds/sky130_fd_sc_hd.gds'),ref(ROOT/'config.mk'))
def test_actual_source_selection():
 x=actual();assert set(x['branches']['reference'])==set(p.HD_CELLS);assert len(x['branches']['treatment'])==7;assert x['eligibleForFlow'] is False

def test_tampered_selection_rejected(tmp_path):
 x=actual();x['branches']['treatment'].pop('research_selected_filler_gap_30');f=tmp_path/'policy.json';f.write_text(json.dumps(x))
 with pytest.raises(ValueError):p.verify(ref(f))

def test_changed_source_rejected(tmp_path):
 x=actual();x['branches']['reference'][p.HD_CELLS[0]]['gds']['sha256']='0'*64;f=tmp_path/'policy.json';f.write_text(json.dumps(x))
 with pytest.raises(ValueError):p.verify(ref(f))

def test_rehashed_valid_policy_roundtrip(tmp_path):
 x=actual();f=tmp_path/'policy.json';f.write_text(json.dumps(x));assert p.verify(ref(f))==x

def test_loads_only_missing_and_fails_closed(monkeypatch):
 import physical_fill_native_v6 as n
 class DB:
  found={'existing'}
  def findMaster(self,name):return name if name in self.found else None
 db=DB();calls=[]
 def evaluate(design,command):
  calls.append(command)
  if command=='read_lef {/new.lef}':db.found.add('new')
 monkeypatch.setattr(n,'tcl',evaluate)
 lefs={'existing':{'path':'/old.lef'},'new':{'path':'/new.lef'}}
 n.load_missing(db,None,['existing','new'],lefs)
 assert calls==['read_lef {/new.lef}']
 db.found.remove('new');monkeypatch.setattr(n,'tcl',lambda *a:None)
 with pytest.raises(ValueError,match='missing filler master'):n.load_missing(db,None,['new'],lefs)
