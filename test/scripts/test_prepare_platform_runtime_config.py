import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('prepare_runtime', ROOT/'scripts/acg_cellgen/prepare_platform_runtime_config.py')
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

class ConfigTest(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
  self.f=self.make('source',b'source'); self.task=Path('/usr/bin/taskset')
  self.assertEqual(str(self.task.resolve()),str(self.task))
  self.t=self.link(self.task)
  self.man=self.make('closure.json',json.dumps({'files':[self.f,self.t]}).encode())
  self.pool=self.make('pool.json',json.dumps({'schemaVersion':'acg.fresh-stage-resource-pool.v1','threadsPerNative':1,'allowedCPUs':[11], 'externalOwners':[]}).encode())
  r=self.f; root=str(self.root)
  self.data={'schemaVersion':'acg.platform-runtime-source-package.v1','staged':{'metadata':{'python':r,'cli':r,'commandRoot':root,'closureManifest':self.man},'dispatch':{'python':r,'supervisor':r,'controller':r,'launcher':r,'root':root,'closureManifest':self.man},'runRoot':root,'resourcePool':self.pool},'site':{'wrapper':r,'openroad':r,'klayout':r,'fixtureSource':r,'measurementSource':r,'fixtureClosureManifest':self.man,'measurementClosureManifest':self.man,'timeoutSeconds':120}}
 def tearDown(self): self.tmp.cleanup()
 def link(self,p): return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
 def make(self,n,b):
  p=self.root/n;p.write_bytes(b);return self.link(p)
 def test_prepare(self):
  a,b=m.prepare(self.data);self.assertEqual(a['schemaVersion'],'acg.staged-worker-config.v3');self.assertEqual(b['schemaVersion'],'acg.site-pdn-runtime.v1');self.assertEqual(len(b['fixtureClosure']),2)
 def test_cli_publication_and_package_hash(self):
  package=self.make('package.json',json.dumps(self.data).encode()); out=self.root/'out';out.mkdir(mode=0o700)
  cmd=[sys.executable,str(ROOT/'scripts/acg_cellgen/prepare_platform_runtime_config.py'),'--package',package['path'],'--package-sha256',package['sha256'],'--output-dir',str(out)]
  result=subprocess.run(cmd,capture_output=True,text=True,check=True); published=json.loads(result.stdout)
  self.assertEqual(published['status'],'prepared-not-activated'); self.assertEqual(len(published['configs']),2)
  for item in published['configs'].values(): self.assertEqual(hashlib.sha256(Path(item['path']).read_bytes()).hexdigest(),item['sha256'])
  self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)
 def test_existing_sources_map(self):
  manifest=self.make('sources.json',json.dumps({'sources':{'source':self.f,'taskset':self.t}}).encode())
  self.assertEqual(len(m.closure(manifest)),2)
 def test_tamper(self):
  Path(self.f['path']).write_bytes(b'changed')
  with self.assertRaisesRegex(ValueError,'hash mismatch'):m.prepare(self.data)
 def test_missing_site_source(self):
  self.data['site']['fixtureSource']=self.make('other',b'o')
  with self.assertRaisesRegex(ValueError,'source absent'):m.prepare(self.data)
 def test_bad_pool(self):
  self.data['staged']['resourcePool']=self.make('wrong',b'{"allowedCPUs":[11,12],"externalOwners":[],"threadsPerNative":1,"schemaVersion":"acg.fresh-stage-resource-pool.v1"}')
  with self.assertRaisesRegex(ValueError,'CPU 11'):m.prepare(self.data)
 def test_symlink(self):
  p=self.root/'alias';p.symlink_to(self.f['path']); self.data['site']['wrapper']={'path':str(p),'sha256':self.f['sha256']}
  with self.assertRaisesRegex(ValueError,'canonical'):m.prepare(self.data)

if __name__=='__main__':unittest.main()
