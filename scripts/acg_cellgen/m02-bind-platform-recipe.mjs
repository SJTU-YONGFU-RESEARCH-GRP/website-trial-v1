import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {loadCandidateConfiguration} from '../../server/modules/acgCellgen/candidateConfig.ts';
import {verifiedFile} from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import {loadResearchLibraryRecipe} from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';
import {loadSitePdnRuntimeConfig} from '../../server/modules/acgCellgen/sitePdnBootstrap.ts';

const [release,output]=process.argv.slice(2);
const root=path.resolve(output);
await fs.mkdir(root,{recursive:true});
const scripts=path.dirname(fileURLToPath(import.meta.url));
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const load=async ref=>JSON.parse(await verifiedFile(ref));
const source=async name=>{
  const file=path.join(scripts,name);
  return {path:file,sha256:sha(await fs.readFile(file))};
};
async function save(name,value){
  const bytes=Buffer.from(JSON.stringify(value,null,2)+'\n');
  const file=path.join(root,name+'-'+sha(bytes)+'.json');
  try{await fs.writeFile(file,bytes,{flag:'wx',mode:0o600});}
  catch(error){if(error.code!=='EEXIST')throw error;}
  const ref={path:file,sha256:sha(bytes)};
  await verifiedFile(ref);
  return ref;
}
let base,recipe,runtime;
const templates=[];
for(const point of ['h7-v095','h7-v105','h9-v095','h9-v105']){
  const binding=JSON.parse(await fs.readFile(path.join(release,point+'-tt-official-recipe-v1/binding.json')));
  assert.equal(binding.point,point);
  const version=await loadResearchLibraryRecipe(binding.recipe);
  const pointConfig=version.groups.find(g=>g.id==='ibex-core-required').points[point];
  assert.deepEqual(pointConfig.qualification,binding.qualification);
  pointConfig.qualification=binding.previous;
  if(!base){base=version;recipe=structuredClone(base);}
  else assert.deepEqual(version,base);
  const q=await load(binding.qualification);
  const named=async (old,name)=>{
    const current=await source(name);
    assert.equal(old.path,current.path);
    return current;
  };
  q.sources[1]=await named(q.sources[1],'research_admission.py');
  const measurement=q.workflowCharacterization;
  const registry=await load(q.characterizationRegistry);
  assert.deepEqual(registry.parserSources,measurement.parserSources);
  assert.equal(registry.records.length,0);
  measurement.parserSources.measuredCharacterization=await named(measurement.parserSources.measuredCharacterization,'measured_characterization_v1.py');
  measurement.parserSources.bridge=await named(measurement.parserSources.bridge,'char_bridge.py');
  measurement.parserSources.scanLibchar=await named(measurement.parserSources.scanLibchar,'../dtco/scan_libchar.py');
  measurement.parserSources.staticChar=await source('static_char.py');
  measurement.parserSources.staticReplay=await source('m02_replay_static_ties.py');
  const antennaBinding=path.resolve(release,point+'-antenna-load-v1/binding.json');
  measurement.antennaLoad={path:antennaBinding,sha256:sha(await fs.readFile(antennaBinding))};
  measurement.parserSources.antennaReplay=await source('m02_bind_antenna_load.py');
  registry.parserSources=measurement.parserSources;
  q.characterizationRegistry=await save(point+'-characterization-registry',registry);
  const archive='/home/duhaochen/dtco-m2-inputs/pex-golden/frozen-sources';
  measurement.archivedProducer={};
  for(const [key,file,digest] of [
    ['bridge','char_bridge.py','59a436329d25fe7936b62981af8feb9edbf31230c3603137c9ddbff3fd22e052'],
    ['scanLibchar','scan_libchar.py','793ee8bdf3452ad0dc2276d48dfd3eaaed462ff410cf74c7809ba5c22cf54bda']]){
    const ref={path:path.join(archive,digest,file),sha256:digest};
    await verifiedFile(ref);
    measurement.archivedProducer[key]=ref;
  }
  const parsers=q.workflowGeometry.parserSources;
  parsers.geometry=await named(parsers.geometry,'research_workflow_physical_v1.py');
  parsers.supportMacro=await source('m02_support_macro_equivalence.py');
  const officialDir=path.resolve(release,point+'-official-geometry-v1');
  const reports=(await fs.readdir(officialDir)).filter(name=>/^official-geometry-[a-f0-9]{64}\.json$/.test(name));
  assert.equal(reports.length,1);
  const officialFile=path.join(officialDir,reports[0]);
  const digest=sha(await fs.readFile(officialFile));
  assert.equal(reports[0],'official-geometry-'+digest+'.json');
  q.workflowGeometry.officialGeometryReport={path:officialFile,sha256:digest};
  parsers.officialGeometry=await source('m02_official_geometry_source.py');
  const supportReport=path.resolve(release,point+'-antenna-measured-plan-v1/support-checks.json');
  q.workflowGeometry.supportReports={path:supportReport,sha256:sha(await fs.readFile(supportReport))};
  parsers.supportMembership=await source('m02_support_candidate_membership.py');
  parsers.supportReader=await source('m02_support_report_readback.py');
  parsers.supportRows=await source('m02_support_row_sources.py');
  parsers.sourceFrame=await source('m02_align_candidate_frames.py');
  q.sitePdnSources.common=await named(q.sitePdnSources.common,'common_site_pdn.py');
  const r=await load(q.sitePdnRuntime);
  r.fixtureSource=await named(r.fixtureSource,'common_site_pdn.py');
  r.measurementSource=await named(r.measurementSource,'site_pdn_selected_measure_v1.py');
  r.fixtureClosure=[r.fixtureSource];
  r.measurementClosure=[r.measurementSource,r.fixtureSource,...await Promise.all(
    ['support_role_resolver.py','research_site_pdn_geometry_v1.py','research_site_pdn_measure_v1.py'].map(source))];
  const rt=await save('site-pdn-runtime',r);
  if(runtime)assert.deepEqual(runtime,rt);
  runtime=rt;
  q.sitePdnRuntime=rt;
  const officialSupport=JSON.parse(await fs.readFile(path.join(release,'official-support-'+point,'readback.json')));
  await verifiedFile(officialSupport.platformConfig);
  q.referenceSiteUsePolicy=officialSupport.platformConfig;
  recipe.groups.find(g=>g.id==='ibex-core-required').points[point].qualification=await save(point+'-qualification',q);
  const input=JSON.parse(await fs.readFile(path.join(release,point+'-antenna-measured-plan-v1/verification-input.json')));
  assert.equal(input.point,point);
  const candidate=await load(input.bootstrap.candidateConfig);
  assert.equal(candidate.templates.length,1);
  assert.equal(candidate.templates[0].id,'research-'+point);
  const receipt=await load(input.receipt);
  const assembly=receipt.preparation.assembly.manifest;
  const supportedFile=path.resolve(release,point+'-antenna-measured-plan-v1/candidate-manifest.json');
  const plan={path:supportedFile,sha256:sha(await fs.readFile(supportedFile))};
  const supported=await load(plan);
  assert.deepEqual(supported.qualificationPlan,input.bootstrap.qualificationPlan);
  const membership=JSON.parse(await fs.readFile(path.join(path.dirname(supportedFile),'support-membership.json')));
  assert.deepEqual(membership.inputs.plan,supported.qualificationPlan);
  assert.deepEqual((await load(membership.inputs.bundle)).source,assembly);
  assert.deepEqual((await load(assembly)).outputs.liberty,candidate.templates[0].baseline.liberty);
  templates.push({...candidate.templates[0],qualification:q,supportPackage:{assembly,plan}});
}
const recipeRef=await save('recipe',recipe);
const config=await save('candidate-config',{schemaVersion:'acg.candidate-config.v1',templates,
  interactionGroups:[{id:'m02-four-coordinate',label:'M02 four-coordinate comparison',
    templates:Object.fromEntries(templates.map(t=>[t.id.slice('research-'.length),t.id]))}]});
await loadSitePdnRuntimeConfig({EDA_ACG_SITE_PDN_CONFIG:runtime.path,EDA_ACG_SITE_PDN_CONFIG_SHA256:runtime.sha256});
await loadResearchLibraryRecipe(recipeRef);
await loadCandidateConfiguration(config);
console.log(JSON.stringify({recipe:recipeRef,candidateConfig:config,sitePdnRuntime:runtime},null,2));
