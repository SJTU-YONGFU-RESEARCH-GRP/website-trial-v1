import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { loadCandidateConfiguration } from '../../server/modules/acgCellgen/candidateConfig.ts';
import { buildCandidatePlan } from '../../server/modules/acgCellgen/candidatePlanBuilder.ts';
import { assembleCandidateGds } from '../../server/modules/acgCellgen/candidateGdsAssembly.ts';

const [release, point, output, antennaFile, antennaLoadFile] = process.argv.slice(2);
assert(['h7-v095','h7-v105','h9-v095','h9-v105'].includes(point));
const root = path.resolve(output);
await fs.mkdir(root,{recursive:true,mode:0o700});
const read = async file => JSON.parse(await fs.readFile(path.join(release,file),'utf8'));
const load = async ref => JSON.parse(await verifiedFile(ref));
const fileRef = async (name,bytes) => {
  const file = path.join(root,name);
  try { await fs.writeFile(file,bytes,{flag:'wx'}); }
  catch (err) { if (err.code!=='EEXIST') throw err; assert(bytes.equals(await fs.readFile(file))); }
  return {path:file,sha256:createHash('sha256').update(bytes).digest('hex')};
};
const jsonRef = (name,data) => fileRef(name,Buffer.from(JSON.stringify(data,null,2)+'\n'));
let antennaMembershipFile=antennaFile;
let treatment;
const base = await read(point+'-bootstrap-support-v1/bootstrap.json');
const bootstrap = await load(base.bootstrap.manifest);
const receipt = await load(base.receipt);
assert.equal(receipt.coordinate,point);
const original = await load(bootstrap.candidateManifest);
const roleDir=point+(point.startsWith('h7') && antennaFile ? '-research-role-view-v2':'-research-role-view');
const roles = await read(roleDir+'/roles.json');
const supply = await read(roleDir+'/supply/binding.json');
assert.deepEqual(supply.source, original.sources.treatment.liberty);
treatment = {lef:roles.lef,liberty:roles.liberty};
const hasPhysical = point.startsWith('h9') || Boolean(antennaFile);
const masters = await load(original.sources.masterList);
const bootstrapGds = await load(bootstrap.gdsManifest);
let gds = original.sources.commonGds;
let masterList = original.sources.masterList;
if (hasPhysical) {
  const physical = await read(point+'-physical-support-v2/physical-support.json');
  assert.deepEqual(roles.source,physical.lef);
  assert.deepEqual(roles.commonGds,physical.commonGds);
  assert.deepEqual(physical.source,receipt.preparation.assembly.manifest);
  const candidates = physical.bindings.map(({master,gds})=>({master,gds}));
  if (antennaFile) {
    const antenna = JSON.parse(await fs.readFile(antennaFile,'utf8'));
    assert.equal(antenna.master,point.startsWith('h7')?'research_7t_antenna_v1':'research_9t_antenna_v3');
    for (const ref of [...antenna.drc,antenna.extraction,antenna.junctionReference]) await verifiedFile(ref);
    const geom = JSON.parse(await fs.readFile(path.join(path.dirname(antennaFile),'geometry.json'),'utf8'));
    assert.deepEqual(geom.gds,antenna.gds);
    assert.deepEqual(geom.bodyTap,physical.bindings.find(b=>b.role==='well_tap').gds);
    if (antennaLoadFile) {
      const bytes=await fs.readFile(antennaLoadFile);
      const binding=JSON.parse(bytes);
      assert.equal(binding.master,antenna.master);
      assert.deepEqual(binding.source,antenna.liberty);
      assert.deepEqual((await load(binding.inputs.distributed)).physicalViews,{
        path:path.resolve(antennaFile),sha256:createHash('sha256').update(await fs.readFile(antennaFile)).digest('hex')
      });
      antenna.liberty=binding.measured;
      antenna.loadBinding={path:path.resolve(antennaLoadFile),sha256:createHash('sha256').update(bytes).digest('hex')};
      antenna.scope='Selected physical views and TT antenna pin capacitance';
      antennaMembershipFile=(await jsonRef('antenna-views.json',antenna)).path;
    }
    const merge = async (base, addition, end, name) => {
      const previous=(await verifiedFile(base)).toString('utf8').trimEnd();
      const cell=(await verifiedFile(addition)).toString('utf8');
      assert(previous.endsWith(end) && !previous.includes(antenna.master));
      return fileRef(name,Buffer.from(previous.slice(0,-end.length)+cell+end+'\n'));
    };
    treatment = {lef:await merge(roles.lef,antenna.lef,'END LIBRARY','selected.lef'),
      liberty:await merge(roles.liberty,antenna.liberty,'}','selected.lib')};
    candidates.push({master:antenna.master,gds:antenna.gds});
  }
  const extra = candidates.map(c=>c.master);
  const union = await assembleCandidateGds({...receipt.settings.assembly.gds,
    baselineGds:[gds],candidates,requiredMasters:[...new Set([...bootstrapGds.identity.requiredMasters,...extra])].sort(),
    outputParent:root,outputName:'common-gds'});
  gds = union.commonGds;
  masterList = await jsonRef('masters.json',[...new Set([...masters,...extra])].sort());
} else {
  assert.deepEqual(roles.source,original.sources.treatment.lef);
}
if (point.startsWith('h7') && antennaFile) {
  const input = await jsonRef('frame-input.json', {
    assembly:receipt.preparation.assembly.manifest,commonGds:gds,lef:treatment.lef
  });
  const {python,timeoutMs} = receipt.settings.assembly.gds;
  await verifiedFile(python,64*1024*1024);
  const script = fileURLToPath(new URL('./m02_align_candidate_frames.py',import.meta.url));
  const {stdout} = await promisify(execFile)(python.path,[script,input.path,path.join(root,'framed-gds')],{timeout:timeoutMs});
  const binding = await load(JSON.parse(stdout));
  assert.deepEqual(binding.source,gds);
  assert.deepEqual(binding.assembly,receipt.preparation.assembly.manifest);
  assert.deepEqual(binding.lef,treatment.lef);
  await verifiedFile(binding.commonGds,64*1024*1024);
  gds = binding.commonGds;
}
const candidate = await buildCandidatePlan({...original.sources,treatment,commonGds:gds,masterList},root);
if (antennaFile) {
  const {python,timeoutMs} = receipt.settings.assembly.gds;
  await verifiedFile(python,64*1024*1024);
  const script = fileURLToPath(new URL('./m02_support_candidate_membership.py', import.meta.url));
  await promisify(execFile)(python.path,[script,candidate.qualificationPlan.path,
    path.resolve(release,point+'-physical-support-v2/physical-support.json'),
    path.resolve(antennaMembershipFile),path.join(root,'support-membership.json')],{timeout:timeoutMs});
  const reportReader = fileURLToPath(new URL('./m02_support_report_readback.py',import.meta.url));
  await promisify(execFile)('/usr/bin/klayout',['-b','-r',reportReader,
    '-rd','membership_path='+path.join(root,'support-membership.json'),
    '-rd','output_path='+path.join(root,'support-checks.json')],{timeout:timeoutMs});
  const rowVerifier = fileURLToPath(new URL('./m02_support_row_sources.py',import.meta.url));
  const {stdout} = await promisify(execFile)(python.path,[rowVerifier,path.join(root,'support-checks.json')],{timeout:timeoutMs});
  await jsonRef('support-row-sources.json',JSON.parse(stdout));

}
const q = await load(candidate.qualificationPlan);
const s = await load(candidate.stagedPlan);
assert.deepEqual(q.branches,s.inputs.branches);
assert.deepEqual(q.common.gds,s.inputs.common.commonGds);
await jsonRef('verification-input.json',{point,receipt:base.receipt,bootstrap:{
  qualificationPlan:candidate.qualificationPlan,candidateConfig:base.bootstrap.candidateConfig
}});
if (base.qualificationBinding && antennaLoadFile) {
  const config = await load(base.bootstrap.candidateConfig);
  const [template] = config.templates;
  assert.equal(config.templates.length,1);
  assert.equal(template.id,'research-'+point);
  const assembled = await load(receipt.preparation.assembly.manifest);
  assert.deepEqual(template.baseline,{lef:assembled.outputs.lef,liberty:assembled.outputs.liberty});
  const geometry=template.qualification.workflowGeometry;
  const prior=await load(geometry.officialGeometryReport);
  const leaf='flow/platforms/sky130hd/lef/sky130_fd_sc_hd_merged.lef';
  const source=prior.files[leaf].source.path;
  assert(source.endsWith('/'+leaf));
  const repo=source.slice(0,-leaf.length-1);
  const invoke=async (script,args)=>{
    const tool=fileURLToPath(new URL(script,import.meta.url));
    return promisify(execFile)(receipt.settings.assembly.gds.python.path,[tool,...args],{timeout:120000});
  };
  await invoke('./m02_verify_candidate_support.py',[path.join(root,'verification-input.json'),path.join(root,'worker')]);
  const result=await invoke('./m02_verify_official_geometry.py',[root,repo,path.join(root,'official-geometry')]);
  geometry.officialGeometryReport=JSON.parse(result.stdout);
  const official=await load(geometry.officialGeometryReport);
  assert.deepEqual(official.plan,candidate.qualificationPlan);
  const reports = await fs.readFile(path.join(root,'support-checks.json'));
  template.qualification.workflowGeometry.supportReports = {
    path:path.join(root,'support-checks.json'),sha256:createHash('sha256').update(reports).digest('hex')
  };
  const platformConfig=path.join(repo,'flow/platforms/sky130hd/config.mk');
  const platformBytes=await fs.readFile(platformConfig);
  template.qualification.referenceSiteUsePolicy={path:platformConfig,sha256:createHash('sha256').update(platformBytes).digest('hex')};
  template.supportPackage = {assembly:receipt.preparation.assembly.manifest,plan:candidate.manifest};
  const configRef = await jsonRef('supported-candidate-config.json',config);
  await loadCandidateConfiguration(configRef);
  await jsonRef('managed-input.json',{point,receipt:base.receipt,qualificationBinding:base.qualificationBinding,
    bootstrap:base.bootstrap,supportedCandidateConfig:configRef,supportedPlan:candidate.manifest});
}
console.log(point,candidate.status,candidate.eligibleForFlow);