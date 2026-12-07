import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {it,expect} from 'vitest';
import {verifyResearchAdmission,validateResearchContext} from '../../server/modules/acgCellgen/researchAdmission.ts';
import {pairedIbexAvailability} from '../../server/modules/acgCellgen/pairedPlan.ts';
const exec=promisify(execFile);
const root=process.cwd(), helper=path.join(root,'scripts/acg_cellgen/research_admission.py');
const pin=async(p:string)=>({path:await fs.realpath(p),sha256:createHash('sha256').update(await fs.readFile(p)).digest('hex')});
it('shares actual Python/native proof semantics; synthetic interfaces do not qualify physics',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'research-parity-'));
 try{
  const code='import sys,json;sys.path.insert(0,sys.argv[1]);from test_research_admission import write_fixture;p,a,_=write_fixture(sys.argv[2]);print(json.dumps([p,a]))';
  const fixture=await exec('/home/duhaochen/LibCharX/.venv/bin/python',['-c',code,path.join(root,'scripts/acg_cellgen'),dir],{timeout:10000,maxBuffer:1024*1024});
  const [plan,admission]=JSON.parse(fixture.stdout);
  const context={admission,python:await pin('/usr/bin/python3'),verifier:await pin(helper)};
  const result=await verifyResearchAdmission(plan,context);
  const raw=await exec(context.python.path,[helper,'--plan',plan.path,'--plan-sha256',plan.sha256,'--admission',admission.path,'--admission-sha256',admission.sha256],{timeout:10000,maxBuffer:1024*1024});
  expect(result).toEqual(JSON.parse(raw.stdout));
  expect(result.available).toBe(false);
  expect(result.checks.filter(c=>c.status==='pass')).toHaveLength(2);
  expect(result.checks.filter(c=>c.status==='missing')).toHaveLength(6);
  const availability=await pairedIbexAvailability(plan,context);
  expect(availability.available).toBe(false);
  expect(availability.reasons.join(' ')).toContain('geometryPhysical: missing');
  await fs.appendFile(admission.path,' ');
  await expect(verifyResearchAdmission(plan,context)).rejects.toThrow(/hash/);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});
it('rejects caller-selected helpers and extra context flags before invoking a process',()=>{
 const r={path:'/tmp/not-authoritative',sha256:'0'.repeat(64)};
 expect(()=>validateResearchContext({admission:r,python:r,verifier:r})).toThrow(/authoritative/);
 expect(()=>validateResearchContext({admission:r,python:r,verifier:r,available:true})).toThrow(/context/);
});


it('accepts only a pinned optional administrator registry reference',()=>{
 const verifier={path:helper,sha256:'0'.repeat(64)};
 const r={path:'/test-only/admin-ref',sha256:'a'.repeat(64)};
 expect(()=>validateResearchContext({admission:r,python:r,verifier,physicalRegistry:r})).not.toThrow();
 expect(()=>validateResearchContext({admission:r,python:r,verifier,physicalRegistry:{...r,pass:true}})).toThrow(/reference/);
 expect(()=>validateResearchContext({admission:r,python:r,verifier,physicalRegistry:true})).toThrow(/reference/);
});

it('accepts only a pinned optional workflow characterization registry reference',()=>{
 const verifier={path:helper,sha256:'0'.repeat(64)};
 const r={path:'/test-only/workflow-registry',sha256:'b'.repeat(64)};
 expect(()=>validateResearchContext({admission:r,python:r,verifier,characterizationRegistry:r})).not.toThrow();
 expect(()=>validateResearchContext({admission:r,python:r,verifier,characterizationRegistry:{...r,expected:true}})).toThrow(/reference/);
 expect(()=>validateResearchContext({admission:r,python:r,verifier,characterizationRegistry:undefined})).toThrow(/reference/);
});

it('forwards the trusted registry to Python instead of granting candidate record authority',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'research-registry-'));
 try{
  const code='import sys,json;sys.path.insert(0,sys.argv[1]);from test_research_admission import write_fixture;p,a,d=write_fixture(sys.argv[2]);print(json.dumps([p,a,d]))';
  const fixture=await exec('/home/duhaochen/LibCharX/.venv/bin/python',['-c',code,path.join(root,'scripts/acg_cellgen'),dir],{timeout:10000,maxBuffer:1024*1024});
  const [plan,admission,doc]=JSON.parse(fixture.stdout);
  doc.branches.treatment.capabilities.measuredCharacterization={kind:'workflow-measured-characterization.v1',records:['absent-record']};
  await fs.writeFile(admission.path,JSON.stringify(doc));
  const registryPath=path.join(dir,'registry.json');
  await fs.writeFile(registryPath,JSON.stringify({schemaVersion:'acg.platform-workflow-characterization-registry.v1',parserSources:{measuredCharacterization:await pin(path.join(root,'scripts/acg_cellgen/measured_characterization_v1.py')),bridge:await pin(path.join(root,'scripts/acg_cellgen/char_bridge.py')),scanLibchar:await pin(path.join(root,'scripts/dtco/scan_libchar.py'))},records:[]}));
  const context={admission:await pin(admission.path),python:await pin('/usr/bin/python3'),verifier:await pin(helper),characterizationRegistry:await pin(registryPath)};
  const result=await verifyResearchAdmission(plan,context);
  expect(result.checks.find(c=>c.branch==='treatment'&&c.capability==='measuredCharacterization')).toMatchObject({status:'missing',reason:'platform characterization record absent: absent-record'});
  await fs.appendFile(registryPath,' ');
  await expect(verifyResearchAdmission(plan,context)).rejects.toThrow(/hash/);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});

it('forwards pinned geometry registry and rejects changed server authority',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'geometry-context-'));
 try{
  const code='import sys,json;sys.path.insert(0,sys.argv[1]);from test_research_admission import write_fixture;p,a,d=write_fixture(sys.argv[2]);d["branches"]["treatment"]["capabilities"]["geometryPhysical"]={"kind":"workflow-physical.v1","records":["absent-record"]};from pathlib import Path;Path(a["path"]).write_text(json.dumps(d));from test_research_admission import ref;print(json.dumps([p,ref(Path(a["path"]))]))';
  const [plan,admission]=JSON.parse((await exec('/home/duhaochen/LibCharX/.venv/bin/python',['-c',code,path.join(root,'scripts/acg_cellgen'),dir],{timeout:10000})).stdout);
  const sources=Object.fromEntries(await Promise.all(Object.entries({geometry:'research_workflow_physical_v1.py',gds:'common_gds_assembly.py',gdsInputs:'physical_bringup_prepare.py',resolver:'support_role_resolver.py'}).map(async([k,n])=>[k,await pin(path.join(root,'scripts/acg_cellgen',n))])));
  const registryPath=path.join(dir,'registry.json');await fs.writeFile(registryPath,JSON.stringify({schemaVersion:'acg.platform-workflow-physical-registry.v1',parserSources:sources,records:[]}));
  const context={admission,python:await pin('/usr/bin/python3'),verifier:await pin(helper),geometryRegistry:await pin(registryPath)};
  const result=await verifyResearchAdmission(plan,context);
  expect(result.checks.find(c=>c.branch==='treatment'&&c.capability==='geometryPhysical')).toMatchObject({status:'missing',reason:'platform physical record absent: absent-record'});
  await fs.appendFile(registryPath,' ');await expect(verifyResearchAdmission(plan,context)).rejects.toThrow(/hash/);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});

it('requires complete paired SITE/PG registry and pinned parser authority',()=>{
 const verifier={path:helper,sha256:'0'.repeat(64)},r={path:'/test-only/ref',sha256:'a'.repeat(64)};
 const base={admission:r,python:r,verifier};
 const registries={reference:r,treatment:r},sources={scoped:r,geometry:r,common:r};
 expect(()=>validateResearchContext({...base,sitePdnRegistries:registries,sitePdnSources:sources})).not.toThrow();
 expect(()=>validateResearchContext({...base,sitePdnRegistries:registries})).toThrow(/authority/);
 expect(()=>validateResearchContext({...base,sitePdnRegistries:{reference:r},sitePdnSources:sources})).toThrow(/authority/);
 expect(()=>validateResearchContext({...base,sitePdnRegistries:registries,sitePdnSources:{...sources,common:{...r,pass:true}}})).toThrow(/reference/);
});

it('forwards both SITE/PG authorities and refuses unbound candidate inputs',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'site-context-'));
 try{
  const code='import sys,json;sys.path.insert(0,sys.argv[1]);from test_research_admission import write_fixture,ref;from pathlib import Path;p,a,d=write_fixture(sys.argv[2]);d["branches"]["reference"]["capabilities"]["sitePdn"]={"kind":"workflow-site-pdn.v1","request":{}};Path(a["path"]).write_text(json.dumps(d));print(json.dumps([p,ref(Path(a["path"]))]))';
  const [plan,admission]=JSON.parse((await exec('/home/duhaochen/LibCharX/.venv/bin/python',['-c',code,path.join(root,'scripts/acg_cellgen'),dir],{timeout:10000})).stdout);
  const rp=path.join(dir,'registry.json');await fs.writeFile(rp,JSON.stringify({schemaVersion:'acg.site-pdn-producer-registry.v1',records:[]}));const r=await pin(rp);
  const sitePdnSources=Object.fromEntries(await Promise.all(Object.entries({scoped:'research_site_pdn_scoped_v1.py',geometry:'research_site_pdn_geometry_v1.py',common:'common_site_pdn.py'}).map(async([k,n])=>[k,await pin(path.join(root,'scripts/acg_cellgen',n))]))) as {scoped:typeof r;geometry:typeof r;common:typeof r};
  const context={admission,python:await pin('/usr/bin/python3'),verifier:await pin(helper),sitePdnRegistries:{reference:r,treatment:r},sitePdnSources};
  const result=await verifyResearchAdmission(plan,context);
  expect(result.checks.find(c=>c.branch==='reference'&&c.capability==='sitePdn')).toMatchObject({status:'mismatch',reason:'SITE/PG selected plan inputs differ'});
  await fs.appendFile(rp,' ');await expect(verifyResearchAdmission(plan,context)).rejects.toThrow(/hash/);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});
