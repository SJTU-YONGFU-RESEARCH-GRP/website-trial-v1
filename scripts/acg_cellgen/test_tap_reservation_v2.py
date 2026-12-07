import copy,unittest
import tap_reservation_v2 as t
class TestTapReservation(unittest.TestCase):
 def setUp(self):
  self.master=dict(name='tap',width=460,height=2720,siteWidth=460,site='s',pg={'VPWR':'VDD','VGND':'VSS'})
  self.rows=[dict(bbox=[0,y,92000,y+2720],site='s',siteWidth=460,orient='R0') for y in (0,5440)]
 def test_checkerboard_actual_body_and_site(self):
  p=t.reserve_plan(self.rows,self.master,1000);self.assertEqual(p['pitchDbu'],27600)
  rows=[[i['bbox'][0] for i in p['insertions'] if i['bbox'][1]==y] for y in (0,5440)]
  self.assertEqual(rows,[[13800,41400,69000],[0,27600,55200,82800]])
  self.assertFalse(p['achievedDistanceQualification'])
 def test_wide_research_not_forced_between_taps(self):
  c={'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'wide':{'contacts':[{'net':'VDD'},{'net':'VSS'}]}}}
  self.assertEqual(t.provider_mode(c,['wide']),'builtin')
 def test_source_observed_absence_is_required(self):
  c={'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'hd':{'contacts':[]}}}
  with self.assertRaises(ValueError):t.provider_mode(c,['hd'])
  c['masters']['hd']['localTapGeometryAbsent']=True
  self.assertEqual(t.provider_mode(c,['hd']),'external')
 def test_unknown_partial_mixed_rejected(self):
  c={'schemaVersion':'acg.master-local-body-contact-catalog.v1','masters':{'a':{'contacts':[{'net':'VDD'}]}}}
  for names in (['a'],['absent'],[]):
   with self.assertRaises(ValueError):t.provider_mode(c,names)
  c['masters']={'a':{'contacts':[{'net':'VDD'},{'net':'VSS'}]},'b':{'contacts':[],'localTapGeometryAbsent':True}}
  with self.assertRaises(ValueError):t.provider_mode(c,['a','b'])
 def test_research_dimensions_derived_not_hd_width(self):
  m=dict(self.master,name='research_tap',width=1020,height=2700,siteWidth=30,site='r')
  rows=[dict(bbox=[1020,y,103020,y+2700],site='r',siteWidth=30,orient='R0') for y in (2700,8100)]
  p=t.reserve_plan(rows,m,1000);self.assertEqual(p['pitchDbu'],27540)
  self.assertEqual([i['bbox'][0] for i in p['insertions'] if i['bbox'][1]==2700],[14790,42330,69870,97410])
 def test_bad_rows_geometry_and_empty_rejected(self):
  for change in ({'orient':'MX'},{'site':'other'},{'siteWidth':30},{'bbox':[0,0,92000,2700]}):
   rows=copy.deepcopy(self.rows);rows[0].update(change)
   with self.assertRaises(ValueError):t.reserve_plan(rows,self.master,1000)
  with self.assertRaises(ValueError):t.reserve_plan(self.rows*2,self.master,1000)
  with self.assertRaises(ValueError):t.reserve_plan([],self.master,1000)
 def test_policy_has_no_spacing_signoff(self):
  self.assertEqual(t.POLICY['distanceUm'],14);self.assertIs(t.POLICY['distanceQualification'],False)
  self.assertEqual(t.digest(t.POLICY),t.digest(dict(reversed(list(t.POLICY.items())))))
if __name__=='__main__':unittest.main()

class SegmentedRows(unittest.TestCase):
 def test_segments_cannot_flip_row_phase(self):
  master=dict(name='tap',width=460,height=2720,siteWidth=460,site='unithd',pg={'P':'VDD','G':'VSS'})
  rows=[dict(bbox=[0,0,46000,2720],site='unithd',siteWidth=460,orient='R0'),dict(bbox=[50000,0,96000,2720],site='unithd',siteWidth=460,orient='R0')]
  with self.assertRaisesRegex(ValueError,'segmented same-y'):t.reserve_plan(rows,master,1000)
