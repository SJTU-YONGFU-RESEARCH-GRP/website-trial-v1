import copy
import hashlib
import unittest
from unittest.mock import patch

import reference_parallel_deck as target


class ReferenceParallelDeckTest(unittest.TestCase):
    def setUp(self):
        self.deck = b'header\n#=== SCHEMATIC OPTIONS ===\nif SCH_SIMPLE\n  schematic.simplify\nend\n'
        self.sha = hashlib.sha256(self.deck).hexdigest()
        self.profile = {'lvs_runner': 'libs.tech/klayout/lvs/sky130.lvs',
                        'assets': {'lvs_deck': {'sha256': self.sha}, 'driver': {'sha256': 'unchanged'}}}

    def test_derived_deck_and_profile_bind_exact_single_change(self):
        with patch.object(target, 'BASE_SHA256', self.sha):
            deck, profile, manifest = target.prepare(self.deck, self.profile)
        self.assertEqual(deck.replace(target.ADDITION, b''), self.deck)
        self.assertEqual(deck.count(b'schematic.combine_devices'), 1)
        self.assertEqual(profile['assets']['lvs_deck']['sha256'], hashlib.sha256(deck).hexdigest())
        self.assertEqual(profile['assets']['driver'], self.profile['assets']['driver'])
        self.assertEqual(manifest['schemaVersion'], target.POLICY)
        self.assertEqual(self.profile['assets']['lvs_deck']['sha256'], self.sha)

    def test_rejects_unknown_deck_and_wrong_profile(self):
        with patch.object(target, 'BASE_SHA256', self.sha):
            with self.assertRaises(ValueError):
                target.prepare(self.deck + b'changed', self.profile)
            profile = copy.deepcopy(self.profile)
            profile['assets']['lvs_deck']['sha256'] = '0' * 64
            with self.assertRaises(ValueError):
                target.prepare(self.deck, profile)
            profile = copy.deepcopy(self.profile)
            profile['lvs_runner'] = 'different'
            with self.assertRaises(ValueError):
                target.prepare(self.deck, profile)


if __name__ == '__main__':
    unittest.main()
