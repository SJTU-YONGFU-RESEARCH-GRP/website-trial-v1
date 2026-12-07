import hashlib
import tempfile
import unittest
from pathlib import Path
from scripts.acg_cellgen.support_readiness import report


class SupportReadinessTest(unittest.TestCase):
    def test_missing_and_conditional_never_eligible(self):
        with tempfile.TemporaryDirectory() as root:
            p = Path(root) / 'source'; p.write_text('frozen')
            c = {'schemaVersion':'acg.support-readiness.contract.v1', 'scope':'diagnostic',
                 'sources':{'source':{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}},
                 'roles':[{'id':'tie','researchStatus':'missing','reason':'no qualified tie','requiredEvidence':['PV']},
                          {'id':'endcap','researchStatus':'conditional_unresolved','reason':'policy','requiredEvidence':['policy']}]}
            r=report(c); self.assertFalse(r['eligibleForFlow']); self.assertEqual(r['missing'],['tie']); self.assertEqual(r['conditionalUnresolved'],['endcap'])
            p.write_text('changed')
            with self.assertRaisesRegex(ValueError, 'hash mismatch'): report(c)

    def test_unreviewed_qualification_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'source'; p.write_text('x')
            c={'schemaVersion':'acg.support-readiness.contract.v1','scope':'x','sources':{'a':{'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}},'roles':[{'id':'tie','researchStatus':'qualified','reason':'x','requiredEvidence':['x']}]}
            with self.assertRaisesRegex(ValueError, 'only records'): report(c)


if __name__ == '__main__': unittest.main()
