import hashlib
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import repaired_cts_prepare_v3 as prep

def ref(p):
    return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}

class BinaryIdentity(unittest.TestCase):
    def test_loader_environment(self):
        self.assertTrue(prep.clean_loader_environment({'PATH':'/bin'}))
        for key in ('LD_PRELOAD','LD_LIBRARY_PATH','LD_AUDIT','TCL_LIBRARY','TCLLIBPATH','PYTHONHOME'):
            self.assertFalse(prep.clean_loader_environment({key:'unsafe'}))

    def test_equal_bytes_at_distinct_paths_and_changed_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            a,b=Path(d)/'a',Path(d)/'b'
            a.write_bytes(b'fixture binary'); b.write_bytes(a.read_bytes())
            ar,br=ref(a),ref(b)
            with patch.object(prep,'FIXTURE_BINARY',str(a)), patch.object(prep,'RUNTIME_BINARY',str(b)), patch.object(prep,'BINARY_SHA',ar['sha256']):
                self.assertTrue(prep.same_executable(ar,br))
                self.assertFalse(prep.same_executable(br,ar))
                b.write_bytes(b'other binary')
                with self.assertRaises(Exception): prep.same_executable(ar,br)
                self.assertFalse(prep.same_executable(ar,ref(b)))

if __name__=='__main__':unittest.main()
