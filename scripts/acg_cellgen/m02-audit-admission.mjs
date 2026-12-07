import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {verifiedFile} from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import {buildCandidatePlan,loadCandidatePlan} from '../../server/modules/acgCellgen/candidatePlanBuilder.ts';
import {loadCandidateConfiguration} from '../../server/modules/acgCellgen/candidateConfig.ts';
import {buildCandidateGeometryRegistry} from '../../server/modules/acgCellgen/candidateGeometryRegistry.ts';
import {buildCandidateCharacterizationRegistry} from '../../server/modules/acgCellgen/candidateCharacterizationRegistry.ts';
import {verifyResearchAdmission} from '../../server/modules/acgCellgen/researchAdmission.ts';

const [sourceDir,outputDir,cornerReceipt]=process.argv.slice(2);
const root=path.resolve(outputDir);
await fs.mkdir(root,{recursive:true,mode:0o700});
const load=async ref=>JSON.parse(await verifiedFile(ref));
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const active=()=>true;
async function put(name,value){
  const bytes=Buffer.from(JSON.stringify(value,null,2)+'\n');
  const ref={path:path.join(root,name+'-'+sha(bytes)+'.json'),sha256:sha(bytes)};
  try{await fs.writeFile(ref.path,bytes,{flag:'wx',mode:0o600});}
  catch(error){if(error.code!=='EEXIST')throw error;}
  await verifiedFile(ref);
  return ref;
}
const source=async name=>JSON.parse(await fs.readFile(path.join(sourceDir,name)));
const input=await source('verification-input.json');
const receipt=await load(input.receipt);
const asm=await load(receipt.preparation.assembly.manifest);
const template=(await loadCandidateConfiguration(input.bootstrap.candidateConfig)).templates[0];
let q=template.qualification;
if(cornerReceipt){
  const binding=JSON.parse(await fs.readFile(cornerReceipt));
  assert.equal(binding.point,input.point);
  assert.deepEqual(await load(binding.previous),q);
  const corrected=await load(binding.qualification);
  assert.deepEqual(corrected,{...q,characterizationRegistry:corrected.characterizationRegistry,workflowCharacterization:{...q.workflowCharacterization,modelSection:'tt'}});
  if(corrected.characterizationRegistry)await verifiedFile(corrected.characterizationRegistry);
  q=corrected;
}
const baseFile=path.resolve(sourceDir,'candidate-manifest.json');
const base=await loadCandidatePlan({path:baseFile,sha256:sha(await fs.readFile(baseFile))});
const worker=await source('worker/readback.json');
assert.deepEqual(worker.plan,input.bootstrap.qualificationPlan);
assert.deepEqual(worker.plan,base.qualificationPlan);
assert.equal(input.point,receipt.coordinate);
const catalog=await load(worker.catalog);
const request=await load(worker.request);
const original=await load(base.qualificationPlan);
assert.deepEqual(request.branches,original.branches);
assert.deepEqual(request.commonGds,original.common.gds);
assert.deepEqual(request.policies,q.policies);
const built=await buildCandidatePlan({...(await load(base.manifest)).sources,masterList:worker.catalog},root,active);
const plan=await load(built.qualificationPlan);
const scope=await load(q.scope);
const v=asm.selection.variables;
const vector=await put('vector',{schemaVersion:'acg.research-architecture-vector.v1',planSha256:built.qualificationPlan.sha256,parameters:{heightTracks:v.cell_height_tracks,accessCount:v.pin_access_count,accessPhase:v.pin_offset_phase,arrangement:v.tx_arrangement,nfetVth0Scale:v.vth0Scale}});
const context={python:q.python,verifier:q.sources[1]};
const capabilities={};
for(const branch of ['reference','treatment']){
  capabilities[branch]={selectedInterface:{kind:'selected-interface.v1',masters:worker.masters[branch]}};
}
const registryErrors={};
if(q.characterizationRegistry)context.characterizationRegistry=q.characterizationRegistry;
try{
  const c=await buildCandidateCharacterizationRegistry({selection:asm.selection,selectedLiberty:plan.branches.treatment.liberty,baselineLiberty:template.baseline.liberty,condition:scope.condition,authority:q.workflowCharacterization,existingRegistry:q.characterizationRegistry,outputRoot:root,active});
  context.characterizationRegistry=c.registry;
  if(c.capability)capabilities.treatment.measuredCharacterization=c.capability;
}catch(error){registryErrors.characterization=error.message;}
if(context.characterizationRegistry){
  const registry=await load(context.characterizationRegistry);
  const matches=(registry.officialBaselines??[]).filter(b=>b.branch==='reference'&&b.selectedLiberty.sha256===plan.branches.reference.liberty.sha256&&b.selectedLiberty.path===plan.branches.reference.liberty.path&&Object.entries(scope.condition).every(([k,v])=>b.expected.condition[k]===v));
  if(matches.length===1)capabilities.reference.measuredCharacterization={kind:'official-library-provenance.v1',record:matches[0].id};
}
try{
  const g=await buildCandidateGeometryRegistry({selection:asm.selection,selectedGds:plan.common.gds,selectedLef:plan.branches.treatment.lef,selectedLiberty:plan.branches.treatment.liberty,authority:q.workflowGeometry,outputRoot:root,active});
  context.geometryRegistry=g.registry;
  if(g.capability)capabilities.treatment.geometryPhysical=g.capability;
  if(g.referenceCapability)capabilities.reference.geometryPhysical=g.referenceCapability;
}catch(error){registryErrors.geometry=error.message;}
context.admission=await put('admission',{schemaVersion:'acg.paired-research-admission.v1',plan:built.qualificationPlan,scope:{kind:'fixed-research-vector',vector,...scope},policies:q.policies,verifierSources:q.sources.slice(1),branches:Object.fromEntries(Object.entries(capabilities).map(([branch,caps])=>[branch,{...plan.branches[branch],capabilities:caps}]))});
const verification=await verifyResearchAdmission(built.qualificationPlan,context);
const result=await put('audit',{point:input.point,scope:'archived selection; managed SITE/PG worker excluded',plan:built.qualificationPlan,context,registryErrors,verification});
console.log(input.point,result.path,JSON.stringify(registryErrors),verification.checks.map(c=>c.branch+'/'+c.capability+'='+c.status).join(' '));
