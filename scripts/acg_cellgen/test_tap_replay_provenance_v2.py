import json
import pytest
import tap_replay_provenance_v2 as v
from physical_continuation_sdc_v1 import ref

def test_snapshot_rebind_checked_and_semantics_preserved(tmp_path,monkeypatch):
 monkeypatch.setattr(v.scoped,'HELPERS',['one.py'])
 root=__import__('pathlib').Path(v.scoped.__file__).resolve().parent
 target={'path':str(root/'one.py'),'sha256':'hash'}
 original={'sourceMapping':{'x':'y'},'helpers':[{'path':'/source/one.py','sha256':'hash'}]}
 derived={'sourceMapping':original['sourceMapping'],'helpers':[target]}
 p=tmp_path/'orig';p.write_text(json.dumps(original));d=tmp_path/'derived';d.write_text(json.dumps(derived))
 monkeypatch.setattr(v.scoped,'policy_payload',lambda mapping,helpers:{'sourceMapping':mapping,'helpers':helpers})
 monkeypatch.setattr(v.scoped,'digest',lambda x:'semantic')
 monkeypatch.setattr(v.snapshot,'rebind_helpers',lambda orig,targets:derived if targets==[target] else {})
 proof={'schemaVersion':'acg.scoped-helper-snapshot-rebind.v1','originalPolicy':ref(p),'executionPolicy':ref(d),'semanticDigest':'semantic','sourceHelpers':original['helpers'],'executionHelpers':[target],'byteIdenticalHelpers':True,'scientificPolicyUnchanged':True}
 report={'snapshotRebind':proof,'policyRef':ref(d)};manifest={'activity':{'policy':ref(p)}}
 v.validate_rebind(report,manifest,root)
 proof['semanticDigest']='wrong'
 with pytest.raises(ValueError,match='semantic'):v.validate_rebind(report,manifest,root)
 proof['semanticDigest']='semantic';proof['byteIdenticalHelpers']=False
 with pytest.raises(ValueError,match='proof'):v.validate_rebind(report,manifest,root)

 with pytest.raises(ValueError,match='snapshot path'):v.validate_rebind({**report,'snapshotRebind':{**proof,'byteIdenticalHelpers':True}},manifest,tmp_path)
