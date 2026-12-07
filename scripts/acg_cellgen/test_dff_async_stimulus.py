import tempfile
import unittest
from pathlib import Path

from dff_producer import check_async_stimulus, sha
from dff_producer_request import _write_timing_deck


class AsyncStimulusTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.pins = dict(D='DIN', CLK='CK', Q='OUT', VDD='VP', VSS='VN',
                         **{'async': 'SN'})
        self.ports = list(self.pins.values())
        netlist = self.root / 'cell.sp'
        netlist.write_text('.subckt latch ' + ' '.join(self.ports) + '\n.ends\n')
        self.request = dict(netlist={'path': str(netlist)}, cellName='latch',
                            pins=self.pins, asyncControl=dict(pin='SN', activeLevel='low'),
                            conditions=dict(vddV=1.8,temperatureC=25),
                            modelEntry={'path': str(self.root/'model.sp')})

    def check(self, alter=None):
        deck = _write_timing_deck(self.request,self.root,0,'setup','rise',1e-9)
        if alter:
            deck.write_text(alter(deck.read_text()))
        timing = dict(simulationNetlist=self.request['netlist'],
                      trials=[dict(trial=0,deckSha256=sha(deck))])
        check_async_stimulus(self.request,timing,self.ports)

    def test_both_polarities_and_renamed_ports(self):
        for level in ('high','low'):
            self.request['asyncControl']['activeLevel'] = level
            self.check()

    def test_historical_floating_set(self):
        with self.assertRaisesRegex(ValueError,'does not drive asynchronous pin SN'):
            self.check(lambda s:s.replace('VASYNC SN','VRN RN'))

    def test_swapped_instance_ports(self):
        with self.assertRaisesRegex(ValueError,'DUT pin order'):
            self.check(lambda s:s.replace('Xdut DIN CK','Xdut CK DIN'))

    def test_async_held_asserted(self):
        with self.assertRaisesRegex(ValueError,'assert then release'):
            self.check(lambda s:s.replace('3.1e-10 1.8 4e-9 1.8','3.1e-10 0 4e-9 0'))
