import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'acg_cellgen'))
import staged_platform_cli_v1 as cli

class CommandTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
    def command(self, op, args):
        p = Path(self.directory.name) / 'command.json'
        data = json.dumps(dict(schemaVersion=cli.SCHEMA, operation=op, arguments=args)).encode()
        p.write_bytes(data)
        return str(p), hashlib.sha256(data).hexdigest()
    def test_exact_forwarding(self):
        args = {'run_ref': {'path':'/internal/run','sha256':'a'*64}, 'stage':'rtl-map'}
        with patch.object(cli.flow, 'prepare_stage', return_value={'path':'/internal/intent','sha256':'b'*64}) as call:
            result = cli.execute(*self.command('prepare_stage', args))
        call.assert_called_once_with(**args)
        self.assertEqual(result['schemaVersion'], cli.RESULT)
        self.assertIs(result['ok'], True)
    def test_digest_and_arguments_fail_closed(self):
        path, digest = self.command('cleanup', {'run_ref':{}, 'stage':'rtl-map', 'extra':True})
        with self.assertRaises(ValueError): cli.execute(path, digest)
        with self.assertRaises(ValueError): cli.execute(path, '0'*64)
    def test_symlink_and_oversized_command_rejected(self):
        path, digest = self.command('cleanup', {'run_ref':{}, 'stage':'rtl-map'})
        link = Path(self.directory.name) / 'link.json'
        link.symlink_to(path)
        with self.assertRaises(ValueError): cli.execute(str(link), digest)
        Path(path).write_bytes(b'x' * 1048577)
        with self.assertRaises(ValueError): cli.execute(path, digest)
    def test_private_dispatch_has_no_caller_lease(self):
        args = {'run_ref': {'path':'/internal/run','sha256':'a'*64}, 'stage':'rtl-map'}
        with patch.object(cli.flow, 'dispatch_stage', return_value={'candidate':{}}) as call:
            result = cli.execute(*self.command('dispatch_stage', args))
        call.assert_called_once_with(**args)
        self.assertEqual(result['value'], {'candidate':{}})
        with self.assertRaises(ValueError):
            cli.execute(*self.command('dispatch_stage', {**args, 'lease_ref':{}}))

    def test_no_inner_is_distinct_and_exact(self):
        args = {'run_ref': {'path':'/internal/run','sha256':'a'*64}, 'stage':'rtl-map'}
        ref = {'path':'/internal/no-inner.json','sha256':'c'*64}
        with patch.object(cli.flow, 'no_inner_attempt_receipt', return_value=ref) as call:
            result = cli.execute(*self.command('no_inner_attempt_receipt', args))
        call.assert_called_once_with(**args)
        self.assertEqual(result['value'], ref)
        with self.assertRaises(ValueError):
            cli.execute(*self.command('no_inner_attempt_receipt', {**args, 'outer_cleanup':True}))

    def test_final_commands_are_private_and_exact(self):
        args = {'run_ref': {'path':'/internal/run','sha256':'a'*64}}
        for op in ('materialize_scientific', 'verify_final'):
            with self.subTest(op=op), patch.object(cli.flow, op, create=True, return_value={'status':'pending'}) as call:
                self.assertEqual(cli.execute(*self.command(op, args))['value'], {'status':'pending'})
                call.assert_called_once_with(**args)
            with self.assertRaises(ValueError):
                cli.execute(*self.command(op, {**args, 'extra': True}))

    def test_availability_forwards_without_materializing(self):
        args = {'run_ref': {'path':'/internal/run','sha256':'a'*64}}
        value = {'available':False,'status':'SCIENTIFIC_REGISTRY_UNAVAILABLE','registry':None,'run':args['run_ref']}
        with patch.object(cli.flow, 'scientific_registry_availability', create=True, return_value=value) as call:
            self.assertEqual(cli.execute(*self.command('scientific_availability', args))['value'], value)
        call.assert_called_once_with(**args)
        self.assertFalse((Path(self.directory.name) / 'scientific-materialized').exists())

    def test_unavailable_operations_fail_closed(self):
        for op in ('verify_stage', '__import__'):
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, 'unavailable'):
                cli.execute(*self.command(op, {}))

if __name__ == '__main__': unittest.main()
