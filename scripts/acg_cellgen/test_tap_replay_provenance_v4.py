import pytest
import tap_replay_provenance_v4 as p

def test_warmstart_seed_rejects_mutations():
 s={'mode':p.replay.PLACEMENT_POLICY['initialization'],'count':1,'originalPlacedSeedDigest':'a'*64,'coordinatesAndStatusPreserved':True}
 p.validate_seed(s)
 for k,v in [('count',0),('count',True),('mode','center'),('coordinatesAndStatusPreserved',False),('originalPlacedSeedDigest','z'*64)]:
  bad=dict(s);bad[k]=v
  with pytest.raises(ValueError):p.validate_seed(bad)
