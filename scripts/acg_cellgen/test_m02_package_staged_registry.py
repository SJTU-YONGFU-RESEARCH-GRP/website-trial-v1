"""Packaging a reviewed registry must never alter the archived verifier or import adapters."""
import ast
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import m02_package_staged_runtime as pack


class RegistryPackageTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'archive'
        self.output = self.root / 'package'
        self.output.mkdir()

        def write(file, data):
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(data)
            return pack.reference(file)

        directory = 'scripts/acg_cellgen/'
        self.verifier = directory + 'fresh_final_pair_verifier_v2.py'
        names = [*pack.HOST_SCRIPTS, self.verifier, directory + 'staged_platform_cli_v1.py',
                 directory + 'supervisor.py', directory + 'controller.py', directory + 'launcher.py']
        sources = {name: write(self.source / name, '# archive\nTRUSTED_REGISTRY = None\n') for name in names}
        self.manifest = write(self.root / 'manifest.json', json.dumps(dict(root=str(self.source),
                              sources=[dict(snapshot=item) for item in sources.values()])))
        cli = sources[directory + 'staged_platform_cli_v1.py']
        python = pack.reference(Path('/usr/bin/python3').resolve())
        dispatch = {role: sources[directory + role + '.py'] for role in ('supervisor','controller','launcher')}
        dispatch.update(python=python, closure=[pack.reference(Path('/usr/bin/taskset'))])
        self.base = write(self.root / 'base.json', json.dumps(dict(metadata=dict(cli=cli['path'],
            cliSha256=cli['sha256'],python=python['path'],pythonSha256=python['sha256']),
            resourcePool=write(self.root/'pool.json','{}'),dispatch=dispatch)))
        self.dep = write(self.root / 'dependency.py', 'raise RuntimeError("must not execute")')
        adapters = {role: dict(source=write(self.root / (role + '.py'), 'raise RuntimeError()'),
                               closure=[self.dep, pack.reference(Path('/usr/bin/taskset'))],entrypoint='verify')
                    for role in ('domain','constraints','power','latch')}
        self.registry = write(self.root / 'registry.json', json.dumps(dict(
            schemaVersion='acg.sequential.replay-producer-registry.v1',producers=adapters)))

    def test_registry_is_bound_in_verifier_and_both_closures(self):
        def package():
            return pack.package(self.output,self.base,self.manifest,self.registry)
        ref = package()
        self.assertEqual(package(),ref)
        config = json.loads(pack.read(ref))
        for section in ('metadata','dispatch'):
            for binding in pack.registry_dependencies(self.registry):
                self.assertEqual(config[section]['closure'].count(binding),1)
        parsed = ast.parse((self.output/'sources'/self.verifier).read_text())
        self.assertEqual(ast.literal_eval(parsed.body[0].value), self.registry)
        self.assertIn('TRUSTED_REGISTRY = None',(self.source/self.verifier).read_text())
        Path(self.dep['path']).write_text('changed')
        with self.assertRaisesRegex(ValueError,'File changed'):
            package()

    def test_missing_adapter_rejected_before_snapshot(self):
        path = Path(self.registry['path'])
        registry = json.loads(path.read_text())
        del registry['producers']['constraints']
        path.write_text(json.dumps(registry))
        with self.assertRaisesRegex(ValueError,'four scientific'):
            pack.package(self.output,self.base,self.manifest,pack.reference(path))
        self.assertFalse((self.output/'sources').exists())

    def test_default_keeps_unconfigured_verifier(self):
        ref = pack.package(self.output,self.base,self.manifest)
        self.assertEqual((self.output/'sources'/self.verifier).read_bytes(),(self.source/self.verifier).read_bytes())
        self.assertNotIn(self.registry,json.loads(pack.read(ref))['metadata']['closure'])


if __name__ == '__main__':
    unittest.main()
