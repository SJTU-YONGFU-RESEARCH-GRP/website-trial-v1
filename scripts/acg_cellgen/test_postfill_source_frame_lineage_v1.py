import sys,types,tempfile,unittest
from pathlib import Path
sys.modules.setdefault('pya',types.ModuleType('pya'))
from postfill_source_frame_audit_v1 import authorize_sources

class Lineage(unittest.TestCase):
 def test_selected_lef_and_gds_and_filler_pair(self):
  with tempfile.TemporaryDirectory() as d:
   lef=Path(d)/'selected.lef';lef.write_text('MACRO M\nEND M\n')
   other=Path(d)/'other.lef';other.write_text('MACRO M\nEND M\n')
   L={'path':str(lef),'sha256':'a'}; X={'path':str(other),'sha256':'b'}; G={'path':'/g','sha256':'c'}; Y={'path':'/y','sha256':'d'}; P={'path':'/p','sha256':'e'}
   plan={'reference':P,'value':{'branches':{'reference':{'lefs':[L],'additionalLefs':[],'tapLef':L,'tapGds':G}},'commonGds':G}}
   mapping={'gdsSources':{'reference':[G]}}; filler={'plan':P,'branches':{'reference':{'M':{'lef':L,'gds':G}}}}
   master={'M':{'lef':L,'gds':G}}
   authorize_sources(master,'reference',plan,mapping,filler,lambda x:x['path'])
   for bad in ({'M':{'lef':X,'gds':G}},{'M':{'lef':L,'gds':Y}}):
    with self.assertRaises(ValueError):authorize_sources(bad,'reference',plan,mapping,filler,lambda x:x['path'])
   with self.assertRaises(ValueError):authorize_sources(master,'treatment',plan,mapping,filler,lambda x:x['path'])
   lef.write_text('MACRO OTHER\nEND OTHER\n')
   with self.assertRaises(ValueError):authorize_sources(master,'reference',plan,mapping,filler,lambda x:x['path'])
if __name__=='__main__':unittest.main()
