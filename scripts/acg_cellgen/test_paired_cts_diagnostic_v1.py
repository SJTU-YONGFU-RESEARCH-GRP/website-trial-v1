import csv,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import paired_cts_diagnostic_v1 as d

LIB='''capacitive_load_unit (1,pf);
cell (FF) { pin (D) { direction:input; capacitance:0.015; }
pin (RN) { direction:input; } pin (Q) { direction:output; } }'''

class InputCaps(unittest.TestCase):
    def test_nominal_inputs_and_explicit_inactive_unavailable(self):
        self.assertAlmostEqual(d.input_inventory(LIB,{'FF/RN'})['FF/D'],15e-15)
    def test_unknown_input_cannot_be_implicit_zero(self):
        with self.assertRaisesRegex(ValueError,'missing'):d.input_inventory(LIB,set())
    def test_control_omission_must_exist(self):
        with self.assertRaisesRegex(ValueError,'unknown inactive'):
            d.input_inventory(LIB,{'FF/RN','FF/MISSING'})
    def test_no_fabricated_inactive_cap(self):
        with self.assertRaisesRegex(ValueError,'invented'):
            d.input_inventory(LIB.replace('pin (RN) {','pin (RN) { capacitance:0;'),{'FF/RN'})
    def test_invalid_cap_and_units(self):
        for value in ('0','-1','nan','inf'):
            with self.assertRaises(ValueError):
                d.input_inventory(LIB.replace('0.015',value),{'FF/RN'})
        with self.assertRaisesRegex(ValueError,'unit'):
            d.input_inventory(LIB.replace('(1,pf)','(1,ff)'),{'FF/RN'})

class Domain(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'observation.tsv'
        self.row=dict(instance='u0',master='INV',pin='A',direction='INPUT',signalType='SIGNAL',
            x='0',y='0',orient='R0',net='n',loads='2',slewRise='.03',slewFall='.08',
            pinCap='1e-14',wireCap='1e-15',totalCap='1.1e-14')
        self.domains={'INV':dict(timingAvailable=True,slewSeconds=[20e-12,100e-12],loadFarads=[10e-15,40e-15])}
    def run_rows(self,rows=None,caps=None,omitted=None):
        with self.path.open('w') as f:
            f.write('# schema=acg.cts-domain-observation.v1 slew=ns net_capacitance=F geometry=DBU\n')
            w=csv.DictWriter(f,fieldnames=list(self.row),delimiter='\t')
            w.writeheader();w.writerows(rows if rows is not None else [self.row])
        return d.parse_observation(self.path,self.domains,caps or {'INV/A':2e-15},omitted or set(),{'n'})
    def test_actual_coordinate_domain(self):
        result=self.run_rows();self.assertEqual(result['outsidePins'],0)
        self.row['slewRise']='.11'
        self.assertEqual(self.run_rows()['outsidePins'],1)
    def test_no_timing_is_explicit_not_zero(self):
        self.domains['INV']={'timingAvailable':False}
        self.assertEqual(self.run_rows()['timingUnavailablePins'],1)
    def test_unknown_actual_pin_rejected(self):
        self.row['pin']='B'
        with self.assertRaisesRegex(ValueError,'unknown capacitance'):self.run_rows()
    def test_mirrored_duplicate_and_invalid_coordinates(self):
        for mutation in ({'orient':'MX'},{'slewRise':'nan'},{'totalCap':'-1'}):
            row=dict(self.row,**mutation)
            with self.assertRaises(ValueError):self.run_rows([row])
        with self.assertRaisesRegex(ValueError,'duplicate'):self.run_rows([self.row,self.row])

class Policy(unittest.TestCase):
    def test_tie_audit_selected_roles_and_one_sink(self):
        s=d.tie_audit_tcl({'roles':{'tie_high':[dict(cell='HI',pin='Y')],
            'tie_low':[dict(cell='LO',pin='Y')]}})
        self.assertIn('$sinks!=1',s);self.assertIn('getBTerms',s)
        self.assertIn('ne {HI}',s);self.assertNotIn('sky130_fd',s)
    def test_bad_tie_identity(self):
        with self.assertRaises(ValueError):
            d.tie_audit_tcl({'roles':{'tie_high':[dict(cell='bad}',pin='Y')],'tie_low':[]}})
    def test_reserved_hook_cannot_replace_frozen_execution(self):
        manifest={'schemaVersion':'acg.paired-ibex-native.v1','planSha256':'a'*64,
                  'makeVariables':{'POST_CTS_TCL':'evil'},'closureAudit':{}}
        with self.assertRaisesRegex(ValueError,'reserved'):d.validate_variables(manifest)

class UnsupportedPulse(unittest.TestCase):
    def test_actual_historical_source_is_preserved_and_high_removed(self):
        source=Path('/home/duhaochen/dtco-m2-inputs/latch-pex-cut-aware-v1/scoped-liberty-assembly-v3/candidate.lib')
        if not source.exists():self.skipTest('retained River fixture absent')
        text=source.read_text();derived=d.latch_diagnostic_derivative(text)
        self.assertIn('rise_constraint (pulse_grid)',text)
        self.assertNotIn('rise_constraint (pulse_grid)',derived)
        self.assertIn('fall_constraint (pulse_grid)',derived)
        with self.assertRaisesRegex(ValueError,'must not be consumed'):d.require_missing_high_pulse(text)
        d.require_missing_high_pulse(derived)
    def test_changed_or_duplicate_historical_table_fails(self):
        with self.assertRaises(ValueError):d.latch_diagnostic_derivative('rise_constraint (pulse_grid) {}')


class Ancestry(unittest.TestCase):
    def row(self,inst,master,pin,direction,net):
        return dict(instance=inst,master=master,pin=pin,direction=direction,net=net)
    def test_missing_ff_clockq_taints_downstream_but_not_explicit_clock(self):
        rows=[self.row('ff','FF','Q','OUTPUT','q'),self.row('b','BUF','A','INPUT','q'),
              self.row('b','BUF','Y','OUTPUT','n'),self.row('c','BUF','A','INPUT','clk'),
              self.row('c','BUF','Y','OUTPUT','ck')]
        domains={'FF':{'timingAvailable':False},'BUF':{'timingAvailable':True}}
        self.assertEqual(d.unknown_slew_nets(rows,domains,set(),{'clk'}),{'q','n'})
    def test_unproven_root_and_multiple_drivers_are_unknown(self):
        rows=[self.row('b','BUF','A','INPUT','root'),self.row('b','BUF','Y','OUTPUT','n'),
              self.row('c','BUF','Y','OUTPUT','n')]
        self.assertEqual(d.unknown_slew_nets(rows,{'BUF':{'timingAvailable':True}},set(),set()),{'root','n'})

if __name__=='__main__':unittest.main()
