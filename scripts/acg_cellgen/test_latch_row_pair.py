import unittest
from latch_row_pair import paired_reference, validate_normalization


def original():
    lines=['.subckt latch D GATE_N Q VDD VSS','*.PININFO D:I GATE_N:I Q:O VDD:B VSS:B']
    lines += [f'XM{i} Q GATE_N n{i} VSS model w=0.65u l=0.15u' for i in range(18)]
    return '\n'.join(lines+['.ends latch'])


class PairReferenceTests(unittest.TestCase):
    def test_original_dimensions_and_separate_signals(self):
        text,proof=paired_reference(original())
        self.assertEqual(len(proof),36)
        self.assertEqual(len({x['pairDevice'] for x in proof}),36)
        self.assertIn('Q0 GATE_N0 c0_n0 VSS model w=0.65u l=0.15u',text)
        self.assertIn('Q1 GATE_N1 c1_n0 VSS model w=0.65u l=0.15u',text)
        self.assertTrue(all(p['unchangedModelAndDimensions']==['model','w=0.65u','l=0.15u'] for p in proof))

    def test_normalization_mismatch_fails_closed(self):
        with self.assertRaisesRegex(ValueError,'normalization evidence'): validate_normalization({}, {}, {})

    def test_normalization_exact_binding(self):
        boundary={'sourceGdsSha256':'original','topcell':'latch','sizeDbu':[30,2700],'sourceOriginDbu':[1890,3400]}
        req={'sourceGds':{'sha256':'normalized'},'sourceLef':{'path':'lef','sha256':'l'},'boundary':{'path':'boundary','sha256':'b'}}
        proof={'schemaVersion':'acg.gds.source-frame.evidence.v1','normalizedGdsSha256':'normalized',
          **boundary,'inverseSignatureExact':True,'inputs':{'lef':req['sourceLef'],'compositeBoundary':req['boundary']},
          'mappedUnions':{'m1':{'exact':True}}}
        validate_normalization(proof,req,boundary)
        proof['sourceOriginDbu']=[0,0]
        with self.assertRaisesRegex(ValueError,'normalization evidence'): validate_normalization(proof,req,boundary)

    def test_wrong_pins_rejected(self):
        with self.assertRaisesRegex(ValueError,'five-port'): paired_reference(original().replace('D GATE_N Q VDD VSS','D Q GATE_N VDD VSS'))

    def test_missing_device_rejected(self):
        with self.assertRaisesRegex(ValueError,'18-MOS'): paired_reference(original().replace('XM0 Q GATE_N n0 VSS model w=0.65u l=0.15u\n',''))

    def test_duplicate_device_rejected(self):
        with self.assertRaisesRegex(ValueError,'duplicate'): paired_reference(original().replace('XM1 ','XM0 '))

    def test_extra_parameter_not_silently_dropped(self):
        with self.assertRaisesRegex(ValueError,'MOS card'): paired_reference(original().replace('w=0.65u','m=2 w=0.65u'))


if __name__=='__main__': unittest.main()
