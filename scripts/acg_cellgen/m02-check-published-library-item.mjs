import fs from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { deepStrictEqual } from 'node:assert';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { candidateLibertyProjection } from '../../server/modules/acgCellgen/candidateAssembly.ts';
import { resolveCandidateWorkflowInputs } from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import { matchLibraryRequirements } from '../../server/modules/acgCellgen/libraryRequirements.ts';

const [file, output, selectionOutput, referenceWorkflow] = process.argv.slice(2);
async function record(path,value) {
  const bytes=JSON.stringify(value,null,2)+'\n';
  if (!selectionOutput) return fs.writeFile(path,bytes,{flag:'wx'});
  const tmp=path+'.'+randomUUID();
  await fs.writeFile(tmp,bytes,{flag:'wx'});
  try {
    try { await fs.link(tmp,path); }
    catch (error) {
      if (error.code!=='EEXIST') throw error;
      deepStrictEqual(JSON.parse(await fs.readFile(path)),value);
    }
  } finally { await fs.unlink(tmp); }
}

const receipt = JSON.parse(await fs.readFile(file));
let recipeSource = receipt.recipe;
if (referenceWorkflow) {
  const parent = JSON.parse(await fs.readFile(referenceWorkflow));
  if (receipt.recipe || !parent.recipe || parent.cell !== receipt.cell ||
      parent.workflow.status !== 'awaiting-qualification') throw new Error('Expected matching reference workflow');
  deepStrictEqual(parent.identity.variables, receipt.identity.variables);
  recipeSource = parent.recipe;
}
const recipe = JSON.parse(await verifiedFile(recipeSource));
const catalog = JSON.parse(await verifiedFile(receipt.catalog));
const entry = catalog.cells.find(item => item.id === receipt.cell);
const scale = receipt.identity.variables.vth0Scale;
if (![0.95,1.05].includes(scale) || entry.config.sha256 !== receipt.configSha256 ||
    receipt.workflow.status !== 'awaiting-qualification') throw new Error('Expected a published coordinate');
const coordinate = 'h' + entry.height + '-v' + (scale === 0.95 ? '095' : '105');
const point = recipe.groups.find(group => group.id === 'ibex-core-required').points[coordinate];
const manifest = JSON.parse(await verifiedFile(point.manifest));
const prototype = JSON.parse(await verifiedFile(recipe.prototype));
const official = await candidateLibertyProjection(prototype.qualification.reference.liberty);
const requirement = manifest.items.find(item => item.catalogEntry === receipt.cell);
await fs.access(receipt.databasePath);
const database = new EdaDatabase(receipt.databasePath);
try {
  const storage = new StorageService(receipt.storageRoot);
  await storage.initialize();
  let profiles = point.settings.nativeProfiles;
  if (referenceWorkflow) {
    const config = JSON.parse(await verifiedFile(entry.config));
    const profile = JSON.parse(await verifiedFile(config.nativeProfile));
    if (receipt.identity.nativeProfileSha256 !== config.nativeProfile.sha256 ||
        profile.cell.master !== entry.master) throw new Error('Replacement profile identity mismatch');
    for (const [role, digest] of Object.entries(profile.sourceHashes)) {
      if (receipt.identity.sourceHashes[role] !== digest || config.cell[role]?.sha256 !== digest)
        throw new Error('Replacement profile source mismatch for ' + role);
    }
    profiles = {...profiles, [config.nativeProfile.sha256]:config.nativeProfile};
  }
  const selection = await resolveCandidateWorkflowInputs(makeRepositories(database), storage,
    receipt.ownerId, [receipt.workflow.id], profiles);
  const [binding] = await matchLibraryRequirements({...manifest,items:[requirement]},
    [{requirementId:requirement.id,catalogEntry:receipt.cell,cell:selection.cells[0]}],official.cells);
  await record(output,{coordinate,requirement,manifest:point.manifest,catalog:receipt.catalog,
    workflowId:receipt.workflow.id,binding,...(referenceWorkflow ? {referenceRecipe:recipeSource,scope:'single replacement cell matched against reference requirement'} : {})});
  if (selectionOutput) {
    await record(selectionOutput,selection);
  }
  console.log(coordinate,requirement.id,binding.masterName);
} finally { database.close(); }
