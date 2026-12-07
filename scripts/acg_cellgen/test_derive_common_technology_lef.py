import unittest
from derive_common_technology_lef import derive

TECH=b'VERSION 5.8 ;\nSITE old\n CLASS CORE ;\nEND old\nEND LIBRARY\n'
LEF=b'SITE observed\n  CLASS CORE ;\n  SIZE 0.03 BY 2.1 ;\n  SYMMETRY Y ;\nEND observed\nMACRO example\n  SITE observed ;\nEND example\n'
PROFILE={'siteWidthNm':30,'siteHeightNm':2100,'rowCount':1}
class TestDerive(unittest.TestCase):
 def test_preserves_original_and_uses_exact_site(self):
  out=derive(TECH,[(PROFILE,LEF)])
  block=LEF[:LEF.index(b'MACRO')]
  self.assertIn(block,out)
  self.assertEqual(out.replace(b'\n'+block+b'\n',b'',1),TECH)
 def test_rejects_wrong_dimensions(self):
  with self.assertRaisesRegex(ValueError,'dimensions'):derive(TECH,[({**PROFILE,'siteHeightNm':2700},LEF)])
 def test_rejects_duplicate(self):
  with self.assertRaisesRegex(ValueError,'duplicate'):derive(TECH,[(PROFILE,LEF),(PROFILE,LEF)])
 def test_rejects_missing_macro_reference(self):
  with self.assertRaisesRegex(ValueError,'macro'):derive(TECH,[(PROFILE,LEF.replace(b'  SITE observed ;',b'  SITE different ;'))])
 def test_rejects_nonterminal(self):
  with self.assertRaisesRegex(ValueError,'terminal'):derive(TECH+b'extra',[(PROFILE,LEF)])
if __name__=='__main__':unittest.main()
