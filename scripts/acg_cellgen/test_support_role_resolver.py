import unittest
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from support_role_resolver import resolve

TECH='''SITE row
 SIZE 1 BY 2 ;
END row
LAYER m1
 TYPE ROUTING ;
END m1
'''

def pin(n,d,u,rect=''):
 return f'''  PIN {n}
    DIRECTION {d} ;
    USE {u} ;
    PORT
      LAYER m1 ;
      {rect}
    END
  END {n}
'''

def macro(n,roles,klass='CORE',width=1, power='VDD', extra=''):
 return f'''MACRO {n}
  PROPERTY ACG_SUPPORT_ROLE "{roles}" ;
  PROPERTY ACG_RAILS "{power},VSS,m1" ;
  CLASS {klass} ;
  SIZE {width} BY 2 ;
  SITE row ;
'''+pin(power,'INOUT','POWER',f'RECT 0 1.8 {width} 2.2 ;')+pin('VSS','INOUT','GROUND',f'RECT 0 -0.2 {width} 0.2 ;')+extra+f'END {n}\n'

SIG=pin('A','INPUT','SIGNAL')+pin('Y','OUTPUT','SIGNAL')
HI=pin('H','OUTPUT','SIGNAL')+pin('L','OUTPUT','SIGNAL')
LEF=macro('tie','tie_high:H,tie_low:L',extra=HI)+macro('buf','abc_driver:Y,resize_buffer:Y,cts_buffer:Y',extra=SIG)+macro('tap','well_tap','CORE WELLTAP')+macro('fill','filler','CORE SPACER')+macro('inv','cts_inverter:Y',extra=SIG)+macro('dio','antenna:A','CORE ANTENNACELL',extra=pin('A','INPUT','SIGNAL'))
PG='''pg_pin ("VDD") { pg_type : "primary_power"; }
pg_pin ("VSS") { pg_type : "primary_ground"; }'''
# Use a newline before attributes to match standard formatted Liberty.
PG=PG.replace('{ pg_type','{\n pg_type').replace('; }',';\n}')
LIB='''cell ("tie") {
'''+PG+'''
pin ("H") {
 direction : "output";
 function : "1";
}
pin ("L") {
 direction : "output";
 function : "0";
}
}
cell ("buf") {
'''+PG+'''
pin ("A") {
 direction : "input";
}
pin ("Y") {
 direction : "output";
 function : "(A)";
}
}
'''
LIB += '''cell ("inv") {
'''+PG+'''
pin ("A") {
 direction : "input";
}
pin ("Y") {
 direction : "output";
 function : "!A";
}
}
cell ("dio") {
'''+PG+'''
pin ("A") {
 direction : "input";
}
}
'''

class ResolverTests(unittest.TestCase):
 def test_complete_and_deterministic(self):
  a=resolve(TECH,LEF,LIB); self.assertEqual(a,resolve(TECH,LEF,LIB)); self.assertFalse(a['eligibleForFlow']); self.assertEqual(a['roles']['tie_high'][0]['pin'],'H'); self.assertEqual(a['rails']['layer'],'m1')
 def test_missing_and_ambiguous(self):
  with self.assertRaisesRegex(ValueError,'missing roles:.*cts_buffer'): resolve(TECH,LEF.replace(',cts_buffer:Y',''),LIB)
  with self.assertRaisesRegex(ValueError,'ambiguous roles:.*abc_driver'): resolve(TECH,LEF+macro('buf2','abc_driver:Y',extra=SIG),LIB+LIB[LIB.index('cell ("buf")'):LIB.index('cell ("inv")')].replace('"buf"','"buf2"',1))
 def test_wrong_logic_rail_site_and_width(self):
  with self.assertRaisesRegex(ValueError,'tie function mismatch'): resolve(TECH,LEF,LIB.replace('function : "1"','function : "0"'))
  with self.assertRaisesRegex(ValueError,'rail interface'): resolve(TECH,LEF.replace('RECT 0 -0.2 1 0.2','RECT 0 -0.3 1 0.2',1),LIB)
  with self.assertRaisesRegex(ValueError,'site geometry'): resolve(TECH,LEF.replace('SIZE 1 BY 2','SIZE 1.1 BY 2',1),LIB)
  with self.assertRaisesRegex(ValueError,'ambiguous filler widths'): resolve(TECH,LEF+macro('fill2','filler','CORE SPACER'),LIB)
 def test_cli_writes_machine_readable_missing_roles(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d)
   for name, data in [('tech',TECH),('lef',LEF.replace(',cts_buffer:Y','')),('lib',LIB)]: (d/name).write_text(data)
   cmd=[sys.executable,str(Path(__file__).with_name('support_role_resolver.py')),'--tech',str(d/'tech'),'--lef',str(d/'lef'),'--liberty',str(d/'lib'),'--output',str(d/'report')]
   run=subprocess.run(cmd,capture_output=True,text=True)
   self.assertEqual(run.returncode,2); data=json.loads((d/'report').read_text()); self.assertIn('cts_buffer',data['missingRoles']); self.assertFalse(data['eligibleForFlow'])
   self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)
 def test_fail_closed_on_unknown_or_unverified_signal(self):
  with self.assertRaisesRegex(ValueError,'unknown or repeated'): resolve(TECH,LEF.replace('well_tap','well_tap,unknown'),LIB)
  with self.assertRaisesRegex(ValueError,'buffer function mismatch'): resolve(TECH,LEF,LIB.replace('function : "(A)"','function : "!A"'))
  with self.assertRaisesRegex(ValueError,'routing layer'): resolve(TECH.replace('TYPE ROUTING','TYPE CUT'),LEF,LIB)

if __name__=='__main__': unittest.main()
