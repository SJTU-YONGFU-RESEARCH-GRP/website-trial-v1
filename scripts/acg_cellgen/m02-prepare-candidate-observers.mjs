/** Operator-side metadata preparation for a constructed candidate, using the site plan loader. */
import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdir, mkdtemp, readFile, realpath, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadStagedSubmissionPlan } from '../../server/modules/acgCellgen/stagedSubmissionPlan.ts';
import { StagedPlatformClient } from '../../server/modules/acgCellgen/stagedPlatformClient.ts';
import { canonical } from '../../server/modules/acgCellgen/pairedReports.ts';

async function digest(file) {
  return { path: await realpath(file), sha256: createHash('sha256').update(await readFile(file)).digest('hex') };
}

async function readAsset(ref) {
  const bytes = await readFile(ref.path);
  if (await realpath(ref.path) !== ref.path || createHash('sha256').update(bytes).digest('hex') !== ref.sha256)
    throw Error('Candidate input changed: '+ref.path);
  return JSON.parse(bytes);
}

async function readPreparedMapping(runRef, recipeRef, inventory) {
  const folder=path.join(path.dirname(runRef.path),'00-rtl-map');
  let intentRef;
  try { intentRef=await digest(path.join(folder,'intent.json')); }
  catch(error) { if(error.code==='ENOENT')return null; throw error; }
  const intent=await readAsset(intentRef);
  const run=await readAsset(runRef);
  const recipe=await readAsset(recipeRef);
  if(intent.status!=='PREPARED'||intent.stage!=='rtl-map'||intent.stageInput.path!==path.join(folder,'stage-input.json')||
     intent.producerRequest.path!==path.join(folder,'prepared','request.json'))
    throw Error('Unexpected prepared mapping stage');
  const stage=await readAsset(intent.stageInput);
  const request=await readAsset(intent.producerRequest);
  for(const record of [intent,stage,request]) {
    if(canonical(record.run)!==canonical(runRef)||canonical(record.recipe)!==canonical(recipeRef)||
       record.runId!==run.runId||record.commonLockSha256!==run.commonLockSha256)
      throw Error('Prepared mapping belongs to a different run');
  }
  if(stage.stage!=='rtl-map'||canonical(request.intent)!==canonical(intent.stageInput)||canonical(request.common)!==canonical(recipe.common))
    throw Error('Prepared mapping input differs from recipe');
  const masters={};
  for(const branch of ['reference','treatment']) {
    const mapped=request.branches[branch], rendered=request.rendered[branch], selected=recipe.branches[branch];
    if(canonical(mapped.library)!==canonical(selected.liberty)||canonical(mapped.lef)!==canonical(selected.lef))
      throw Error('Prepared mapping library differs');
    for(const variable of ['BC_LIB_FILES','TC_LIB_FILES','WC_LIB_FILES','LIB_FILES','DFF_LIB_FILE']) {
      const prefix='export '+variable+' := ';
      const values=rendered.config.split('\n').filter(line=>line.startsWith(prefix));
      if(values.length!==1||values[0]!==prefix+selected.liberty.path)throw Error('Mapping configuration differs: '+variable);
    }
    const latch=mapped.interface.latches.N;
    const pins=inventory.branches[branch].supported[latch.master];
    if(!pins||pins.D!==latch.data||pins.G!==latch.enable||pins.Q!==latch.output)
      throw Error('Mapping uses a latch outside the selected observer inventory');
    const negativeModule=rendered.latchMap.match(/module\s+\$_DLATCH_N_\s*\([^;]*;([\s\S]*?)endmodule/);
    const instance=latch.master+' _TECHMAP_REPLACE_ (.'+pins.D+'(D), .'+pins.G+'(E), .'+pins.Q+'(Q));';
    if(negativeModule?.[1].trim()!==instance)throw Error('Rendered negative latch mapping differs');
    masters[branch]=latch.master;
  }
  await readAsset(intentRef);
  return {intent:intentRef,request:intent.producerRequest,masters,clock:request.clock,rtlFiles:recipe.common.rtl.length};
}

const [recipeFile, candidateFile, preparationRoot, destination, option, runFile, ...extra] = process.argv.slice(2);
if (extra.length || (option !== undefined && (option !== '--run' || !runFile))) throw Error('Expected --run <run.json>');
if (!destination) throw Error('Expected site library recipe, candidate web qualification receipt, observer preparation root and destination');
const configRef = (await readAsset(await digest(recipeFile))).stagedConfig;
const config = await readAsset(configRef);
const candidateRef = await digest(candidateFile);
const candidate = await readAsset(candidateRef);
const chain = await readAsset(candidate.chain);
const view = chain.view?.data;
if (view?.status !== 'constructed' || view.id !== candidate.candidate || chain.coordinate !== candidate.coordinate ||
    view.result?.qualificationPlanSha256 !== candidate.plan.sha256 || !/^[a-f0-9]{64}$/.test(view.result.stagedPlanSha256))
  throw Error('Candidate and constructed result differ');
await readAsset(candidate.plan);
const planHash = view.result.stagedPlanSha256;
const planRef = {path:path.join(path.dirname(candidate.plan.path),'staged-'+planHash+'.json'),sha256:planHash};
const plan = await loadStagedSubmissionPlan(planRef);
if (canonical(plan.qualificationPlan) !== canonical(candidate.plan)) throw Error('Candidate qualification plan differs');
const client = new StagedPlatformClient(config.metadata);
const runRef = runFile ? await digest(runFile) : null;
let recipeRef;
if (runRef) {
  const relative = path.relative(config.runRoot, runRef.path);
  if (relative.startsWith('..'+path.sep) || path.isAbsolute(relative) || path.basename(relative)!=='run.json')
    throw Error('Run outside the configured execution root');
  const run = await readAsset(runRef);
  const recipe = await readAsset(run.recipe);
  if (canonical(run.resourcePool)!==canonical(config.resourcePool) ||
      canonical(recipe.common)!==canonical(plan.inputs.common) || canonical(recipe.branches)!==canonical(plan.inputs.branches))
    throw Error('Run does not use the selected candidate inputs');
  const probe = await client.command('scientific_availability',{run_ref:runRef},()=>true);
  if (canonical(probe.run)!==canonical(runRef)) throw Error('Runtime did not verify the selected run');
  recipeRef=run.recipe;
}
await mkdir(destination,{recursive:true});
const root = await mkdtemp(path.join(await realpath(destination),'candidate-'));
if (!runRef) {
  recipeRef = await client.command('create_recipe', { ...plan.inputs, output:path.join(root,'recipe.json') }, ()=>true);
  if(recipeRef.path !== path.join(root,'recipe.json')) throw Error('Unexpected recipe location');
}
const recipe = await readAsset(recipeRef);
if(canonical(recipe.branches)!==canonical(plan.inputs.branches) || canonical(recipe.common)!==canonical(plan.inputs.common))
  throw Error('Recipe differs from selected candidate');
const inputs = path.join(root,'site-inputs.json');
await writeFile(inputs,JSON.stringify({config:configRef,recipe:recipeRef,run:runRef}),{flag:'wx'});
const scripts = path.dirname(fileURLToPath(import.meta.url));
const python = (script,...args)=>JSON.parse(execFileSync(config.metadata.python,['-B',path.join(scripts,script),...args],{encoding:'utf8'}));
const ff = path.join(root,'ff'), latch = path.join(root,'latch');
const ffSource = path.join(preparationRoot,'ff-fresh-domain-integration-v12','host-preparation.json');
const latchSource = path.join(preparationRoot,'latch-fresh-qualification-producer-v12','host-preparation.json');
const ffObserver = python('m02_prepare_site_ff_observer.py',ffSource,inputs,ff);
const latchObserver = python('m02_prepare_site_latch_observer.py',latchSource,inputs,ff,latch);
const inventory = python('m02_site_latch_inventory.py',inputs,ff,path.join(path.dirname(latchSource),'latch_domain.py'));
for(const branch of ['reference','treatment'])
  if(canonical(inventory.branches[branch].library)!==canonical(plan.inputs.branches[branch].liberty))throw Error('Latch inventory library differs');
await loadStagedSubmissionPlan(planRef);
await readAsset(configRef);
await readAsset(candidateRef);
await readAsset(candidate.chain);
if (runRef) await readAsset(runRef);
const mapping = runRef ? await readPreparedMapping(runRef,recipeRef,inventory) : null;
const result = {mapping,run:runRef,scope:'candidate observer preparation',candidate:candidate.candidate,coordinate:candidate.coordinate,webQualification:candidateRef,plan:planRef,recipe:recipeRef,ffObserver,latchObserver,inventory};
const receipt = path.join(root,'observer-preparation.json');
await writeFile(receipt,JSON.stringify(result,null,2)+'\n',{flag:'wx'});
console.log(JSON.stringify(await digest(receipt)));
