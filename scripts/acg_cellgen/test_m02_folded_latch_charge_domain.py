import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import m02_folded_latch_charge_domain as domain


class ChargeDomainVerification(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.plan = self.save('prepared.json', {'bindings': []})
        self.rows = {str(i): {'measurements': {'direct': 'd', 'independent': 'i'}, 'status': 'passed',
                              'internalEnergy': {'status': 'passed'}} for i in range(12)}
        self.archive = {'point': 'p', 'plan': self.plan, 'records': {}, 'comparisons': {},
                        'pairedEvents': {event: {m: {'measurement': r} for m, r in row['measurements'].items()}
                                         for event, row in self.rows.items()}}
        self.replay = {'point': 'p', 'plan': self.plan, 'events': self.rows, 'eligibleForFlow': False}

    def save(self, name, data):
        path = self.out / name
        path.write_text(json.dumps(data))
        return domain.ref(path)

    def run_verify(self):
        receipt = self.save('acquisition-readback.json', self.archive)
        self.save('acquisition-progress.json', dict(point='p', stage='acquired', plan=self.plan, readback=receipt))
        with patch.object(domain, 'read_progress', return_value=self.replay):
            return domain.verify('p', self.out / 'functional.json', self.out)

    def test_substituted_event_receipt(self):
        self.archive['pairedEvents']['1']['direct']['measurement'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'event 1'):
            self.run_verify()

    def test_energy_disagreement(self):
        self.rows['2']['internalEnergy']['status'] = 'failed'
        with self.assertRaisesRegex(ValueError, 'event 2'):
            self.run_verify()

    def test_missing_event(self):
        del self.archive['pairedEvents']['0']
        with self.assertRaisesRegex(ValueError, 'different inputs'):
            self.run_verify()
