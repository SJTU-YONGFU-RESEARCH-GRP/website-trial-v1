import re
import unittest
from support_role_manifest import resolve_manifest
from test_support_role_resolver import TECH, LEF, LIB, macro, SIG


def manifest():
    roles = {
        'tie': ['tie_high:H', 'tie_low:L'],
        'buf': ['abc_driver:Y', 'resize_buffer:Y', 'cts_buffer:Y'],
        'tap': ['well_tap'], 'fill': ['filler'], 'inv': ['cts_inverter:Y'],
        'dio': ['antenna:A'],
        'other_branch_buf': ['abc_driver:Y'],
    }
    return {'schemaVersion': 'acg.support-role-manifest.v1', 'candidates': [
        {'cell': cell, 'roles': rs, 'rails': ['VDD', 'VSS', 'm1']} for cell, rs in roles.items()
    ]}


def plain_lef():
    return re.sub(r'(?m)^\s*PROPERTY ACG_(?:SUPPORT_ROLE|RAILS) "[^\n]+\n', '\n', LEF)


class ManifestTests(unittest.TestCase):
    def test_only_selected_library_candidates_apply(self):
        a = resolve_manifest(TECH, plain_lef(), LIB, manifest())
        self.assertEqual(a, resolve_manifest(TECH, plain_lef(), LIB, manifest()))
        self.assertNotIn('other_branch_buf', a['selectedCandidates'])
        self.assertFalse(a['eligibleForFlow'])
        self.assertIn('sequential mapping', a['unverifiedGates'])

    def test_actual_logic_and_ambiguity_fail_closed(self):
        with self.assertRaisesRegex(ValueError, 'buffer function mismatch'):
            resolve_manifest(TECH, plain_lef(), LIB.replace('function : "(A)"', 'function : "!A"'), manifest())
        m = manifest()
        m['candidates'].append({'cell':'buf2', 'roles':['abc_driver:Y'], 'rails':['VDD','VSS','m1']})
        extra = re.sub(r'(?m)^\s*PROPERTY ACG_(?:SUPPORT_ROLE|RAILS) "[^\n]+\n', '\n', macro('buf2','abc_driver:Y',extra=SIG))
        lib2 = LIB[LIB.index('cell ("buf")'):LIB.index('cell ("inv")')].replace('"buf"','"buf2"',1)
        with self.assertRaisesRegex(ValueError, 'ambiguous roles:.*abc_driver'):
            resolve_manifest(TECH, plain_lef()+extra, LIB+lib2, m)

    def test_reject_injected_annotations_and_bad_manifest(self):
        with self.assertRaisesRegex(ValueError, 'already contains'):
            resolve_manifest(TECH, LEF, LIB, manifest())
        m = manifest(); m['candidates'].append(m['candidates'][0])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            resolve_manifest(TECH, plain_lef(), LIB, m)

if __name__ == '__main__': unittest.main()
