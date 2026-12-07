import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'acg_cellgen'))
import staged_dispatch_controller_v1 as adapter

class AdapterTest(unittest.TestCase):
    def test_exact_stage_and_command_binding(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'command.json'
            data=json.dumps({'schemaVersion':'acg.paired-staged-command.v1','operation':'dispatch_stage','arguments':{'stage':'rtl-map','run_ref':{}}}).encode()
            p.write_bytes(data)
            argv=['_controller','rtl-map',str(p),hashlib.sha256(data).hexdigest(),'/lease','a'*64,'/native']
            with patch.object(adapter.cli,'execute',return_value={'ok':True}) as call, contextlib.redirect_stdout(io.StringIO()):
                adapter.main(argv)
            call.assert_called_once_with(str(p),argv[3])
            for invalid in ([*argv[:1],'repair',*argv[2:]], [*argv[:3],'0'*64,*argv[4:]]):
                with self.assertRaises(ValueError): adapter.main(invalid)

    def test_rejects_symlink_and_oversized_command(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'large'; p.write_bytes(b'x' * 1048577)
            link=Path(d)/'link'; link.symlink_to(p)
            for candidate in (p, link):
                with self.assertRaises(ValueError):
                    adapter.main(['_controller','rtl-map',str(candidate),'0'*64,'/lease','a'*64,'/native'])

if __name__ == '__main__': unittest.main()
