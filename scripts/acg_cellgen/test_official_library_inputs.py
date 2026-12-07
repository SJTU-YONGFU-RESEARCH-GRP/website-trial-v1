import unittest
from official_library_inputs import convert, convert_dimension

BLOCK='''.subckt official A VGND VNB VPB VPWR Y
X1 Y A VGND VNB sky130_fd_pr__special_nfet_01v8 w=420000u l=150000u
X2 Y A VPWR VPB sky130_fd_pr__pfet_01v8_hvt w=1e+06u l=150000u
.ends
'''
MAP={'A':'A','VGND':'VSS','VNB':'VSS','VPB':'VDD','VPWR':'VDD','Y':'Y'}
DIRECTIONS={'A':'INPUT','VSS':'GROUND','VDD':'POWER','Y':'OUTPUT'}
class OfficialInputsTest(unittest.TestCase):
    def test_dimensions_and_model_mapping(self):
        self.assertEqual(convert_dimension('420000u'),'0.42u');self.assertEqual(convert_dimension('1e+06u'),'1u')
        out,record=convert(BLOCK,'official',MAP,DIRECTIONS)
        self.assertIn('sky130_fd_pr__special_nfet_01v8 w=0.42u l=0.15u',out);self.assertIn('sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u',out)
        self.assertEqual(record['devices'][0]['sourceModel'],'sky130_fd_pr__special_nfet_01v8')
    def test_reject_unknown_and_unsafe(self):
        for block in (BLOCK.replace('sky130_fd_pr__special_nfet_01v8','unknown'),BLOCK.replace('w=420000u','w=420000'),BLOCK.replace('VGND VNB sky','VGND VPB sky')):
            with self.subTest(block=block),self.assertRaises(ValueError):convert(block,'official',MAP,DIRECTIONS)
        unsafe=dict(MAP,A='VSS')
        with self.assertRaises(ValueError):convert(BLOCK,'official',unsafe,DIRECTIONS)
    def test_deterministic_bijective_internal_nodes(self):
        b=BLOCK.replace('Y A VGND VNB','tmp# A VGND VNB').replace('Y A VPWR VPB','Y tmp# VPWR VPB')
        out,r=convert(b,'official',MAP,DIRECTIONS);self.assertEqual(r['internalNodeMap'],{'tmp#':'net_1'});self.assertEqual(out.count('net_1'),2)

class ExactModelInputsTest(unittest.TestCase):
    def test_exact_three_model_names_and_polarities(self):
        for nmodel in ('sky130_fd_pr__nfet_01v8','sky130_fd_pr__special_nfet_01v8'):
            out,r=convert(BLOCK.replace('sky130_fd_pr__special_nfet_01v8',nmodel),'official',MAP,DIRECTIONS)
            self.assertIn(nmodel+' w=0.42u l=0.15u',out)
            self.assertEqual([d['sourceModel'] for d in r['devices']],[d['generatorModel'] for d in r['devices']])
            self.assertEqual([d['devicePolarity'] for d in r['devices']],['nmos','pmos'])
            self.assertEqual([d['thresholdFlavor'] for d in r['devices']],['SVT','HVT'])
            self.assertTrue(r['modelsPreserved'])
    def test_identity_ports_and_separate_body_pins(self):
        ports=BLOCK.splitlines()[0].split()[2:];mapping={p:p for p in ports}
        directions={'A':'INPUT','Y':'OUTPUT','VGND':'GROUND','VNB':'GROUND','VPWR':'POWER','VPB':'POWER'}
        out,r=convert(BLOCK,'official',mapping,directions)
        self.assertEqual(out.splitlines()[0],BLOCK.splitlines()[0])
        self.assertIn('Y A VGND VNB sky130_fd_pr__special_nfet_01v8',out)
        self.assertIn('Y A VPWR VPB sky130_fd_pr__pfet_01v8_hvt',out)
        self.assertEqual(r['bodyPortMap'],{'VNB':'VNB','VPB':'VPB'})
        self.assertEqual(r['portPolicy'],'identity')
    def test_legacy_body_collapse_explicitly_recorded(self):
        _,r=convert(BLOCK,'official',MAP,DIRECTIONS)
        self.assertEqual(r['bodyPortMap'],{'VNB':'VSS','VPB':'VDD'})
        self.assertEqual(r['portPolicy'],'explicit-mapping')
    def test_resistor_x_and_unknown_pfet_never_become_mos(self):
        for model in ('sky130_fd_pr__res_generic_po','sky130_fd_pr__pfet_01v8','unrecognized_nfet'):
            with self.subTest(model=model),self.assertRaises(ValueError):
                convert(BLOCK.replace('sky130_fd_pr__pfet_01v8_hvt',model),'official',MAP,DIRECTIONS)
        resistor='Xres Y A sky130_fd_pr__res_generic_po w=330000u l=300000u'
        with self.assertRaises(ValueError):convert(BLOCK.replace(BLOCK.splitlines()[1],resistor),'official',MAP,DIRECTIONS)
    def test_body_polarity_and_dimension_rejection(self):
        for old,new in [('VPWR VPB sky','VPWR VNB sky'),('w=420000u','w=0u'),('l=150000u','l=-1u'),('l=150000u','l=nanu')]:
            with self.subTest(new=new),self.assertRaises(ValueError):convert(BLOCK.replace(old,new),'official',MAP,DIRECTIONS)
    def test_unit_contract_has_no_double_scale(self):
        from decimal import Decimal
        # Original 150000u evaluates to .15 before source scale=1u =>150nm.
        native=convert_dimension('150000u')
        self.assertEqual(native,'0.15u')
        self.assertEqual(Decimal(native[:-1])*Decimal('1e-6')*Decimal('1e9'),Decimal(150))
        self.assertEqual(Decimal('150000')*Decimal('1e-6')*Decimal('1e-6')*Decimal('1e9'),Decimal(150))
        # A source already written 0.15u means something different at scale=1u.
        self.assertEqual(convert_dimension('0.15u'),'0.00000015u')
        self.assertNotEqual(Decimal(native[:-1])*Decimal('1e-6')*Decimal('1e-6')*Decimal('1e9'),Decimal(150))
    def test_case_insensitive_source_body_pins(self):
        out,_=convert(BLOCK.replace('Y A VGND VNB','Y A vgnd vnb').replace('Y A VPWR VPB','Y A vpwr vpb'),'official',MAP,DIRECTIONS)
        self.assertIn('Y A VSS VSS sky130_fd_pr__special_nfet_01v8',out)
        self.assertIn('Y A VDD VDD sky130_fd_pr__pfet_01v8_hvt',out)
    def test_reordered_dimensions_named_ends(self):
        out,r=convert(BLOCK.replace('w=420000u l=150000u','l=150000u w=420000u').replace('.ends','.ends official'),'official',MAP,DIRECTIONS)
        self.assertIn('w=0.42u l=0.15u',out)
        self.assertEqual(r['devices'][0]['sourceWidth'],'w=420000u')
        self.assertEqual(r['devices'][0]['sourceLength'],'l=150000u')

if __name__=='__main__':unittest.main()

