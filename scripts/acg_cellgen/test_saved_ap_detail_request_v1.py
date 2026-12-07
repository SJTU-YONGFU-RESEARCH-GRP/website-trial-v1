import unittest
from unittest.mock import patch
import saved_ap_detail_request_v1 as s
class RequestTests(unittest.TestCase):
 def test_allocation(self):
  req={'path':'/tmp/request','sha256':'1'*64};r={'nativeOutput':'/tmp/native','timeoutSeconds':3600}
  a={'schemaVersion':'acg.scheduler.allocation.v1','operation':'physical-diagnostic-saved-ap-detail','plan':req,'executionOutput':'/tmp/execution','nativeOutput':'/tmp/native','threads':1,'cpu':14,'nativeWallSeconds':3600,'wallSeconds':3604,'noRetry':True}
  s.allocation(a,req,r,'/tmp/execution',{14})
  for k,v in [('cpu',7),('nativeWallSeconds',3599),('noRetry',False),('plan',{})]:
   bad=dict(a);bad[k]=v
   with self.assertRaises(ValueError):s.allocation(bad,req,r,'/tmp/execution',{14})
 def test_branch_and_driver_identity_fail_closed(self):
  checkpoint={'path':'/tmp/global.odb','sha256':'a'*64};action={'path':'/tmp/action','sha256':'b'*64}
  q={'stage':'detail','branch':'reference','checkpoint':checkpoint,'nativeOutput':'/tmp/native','action':action}
  closure=[s.ref(p) for p in [s.driver.__file__,s.guard.__file__,s.checked_tcl.__file__,s.__file__]]
  r={'schema':s.SCHEMA,'eligibleForFlow':False,'eligibleForPpa':False,'baseRequest':{'name':'base'},'driverConfig':{'name':'config'},'branch':'reference','checkpoint':checkpoint,'nativeOutput':'/tmp/native','timeoutSeconds':3600,'closure':closure}
  config={'schema':'acg.saved-ap-detail-driver.v1','action':action,'checkpoint':checkpoint,'closure':closure,'scratch':'/tmp/native/saved-ap-gate'}
  def reader(ref):return q if ref.get('name')=='base' else config
  with patch.object(s,'read',side_effect=reader),patch.object(s.base,'check',return_value={}):
   s.check(r)
   with self.assertRaises(ValueError):s.check(dict(r,branch='treatment'))
   altered=dict(config,checkpoint={'path':'/tmp/stale','sha256':'c'*64})
   with patch.object(s,'read',side_effect=lambda ref:q if ref.get('name')=='base' else altered):
    with self.assertRaises(ValueError):s.check(r)
 def test_driver_actual_files_are_bound(self):
  self.assertEqual(64,len(s.ref(s.driver.__file__)['sha256']))
if __name__=='__main__':unittest.main()
