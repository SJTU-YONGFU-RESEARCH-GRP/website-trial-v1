import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from library_inputs import create, parse_one

SOURCE = b'.subckt inv A X VDD VSS\nX1 X A VSS VSS nmos w=900n l=150n\nX2 X A VDD VDD pmos w=0.9u l=0.15u\n.ends inv\n'
DIRECTIONS = {'A':'INPUT','X':'OUTPUT','VDD':'POWER','VSS':'GROUND'}

class LibraryInputTests(unittest.TestCase):
    def parse(self, data=SOURCE, directions=DIRECTIONS):
        return parse_one(data, 'inv', directions, 'VDD', 'VSS')

    def test_actual_units_and_explicit_pininfo(self):
        record, output = self.parse()
        self.assertEqual([d['polarity'] for d in record['devices']], ['NMOS','PMOS'])
        self.assertEqual(record['devices'][0]['widthNm'], record['devices'][1]['widthNm'])
        self.assertIn(b'*.PININFO A:I X:O VDD:B VSS:B', output)
        self.assertIn(b'X1 X A VSS VSS nmos w=900n l=150n', output)

    def test_reject_unknown_model_wrong_body_and_ambiguous_dimensions(self):
        for source in [SOURCE.replace(b'nmos',b'unknown'), SOURCE.replace(b'VSS VSS nmos',b'VSS VDD nmos'), SOURCE.replace(b'900n',b'900'), SOURCE.replace(b'l=150n',b'l=150n m=2')]:
            with self.subTest(source=source), self.assertRaises(ValueError): self.parse(source)

    def test_reject_missing_or_conflicting_directions_and_duplicate_cell(self):
        with self.assertRaises(ValueError): self.parse(directions={'A':'INPUT'})
        with self.assertRaises(ValueError): self.parse(SOURCE+SOURCE)
        with self.assertRaises(ValueError): self.parse(SOURCE.replace(b'X1 X A',b'*.PININFO A:O X:O VDD:B VSS:B\nX1 X A'))

    def test_manifest_hash_and_source_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'source.sp'; source.write_bytes(SOURCE)
            req={'schemaVersion':'acg.library-input.request.v1','source':{'path':str(source),'sha256':hashlib.sha256(SOURCE).hexdigest()},'cells':[{'name':'inv','directions':DIRECTIONS,'power':'VDD','ground':'VSS'}],'outputDirectory':str(root/'out')}
            request=root/'request.json';request.write_text(json.dumps(req))
            result=create(request)
            self.assertFalse(result['eligibleForFlow']);self.assertEqual(source.read_bytes(),SOURCE)
            self.assertEqual(result['cells'][0]['inputSha256'],hashlib.sha256((root/'out/inv.sp').read_bytes()).hexdigest())
            with self.assertRaises(ValueError): create(request)
            req['source']['sha256']='0'*64;req['outputDirectory']=str(root/'bad');request.write_text(json.dumps(req))
            with self.assertRaises(ValueError): create(request)
            self.assertFalse((root/'bad').exists())

if __name__ == '__main__': unittest.main()
