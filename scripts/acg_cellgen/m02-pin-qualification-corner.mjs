// Derive a new administrator recipe from measured SKY130 TT workflow artifacts.
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {verifiedFile} from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import {loadResearchLibraryRecipe} from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';

const [receiptFile,out,officialBinding]=process.argv.slice(2);
const read=async ref=>JSON.parse(await verifiedFile(ref));
const root=path.resolve(out);
await fs.mkdir(root,{recursive:true,mode:0o700});
async function publish(name,value){
  const bytes=Buffer.from(JSON.stringify(value,null,2)+'\n');
  const sha256=createHash('sha256').update(bytes).digest('hex');
  const ref={path:path.join(root,name+'-'+sha256+'.json'),sha256};
  try{await fs.writeFile(ref.path,bytes,{flag:'wx',mode:0o600});}
  catch(error){if(error.code!=='EEXIST')throw error;}
  await verifiedFile(ref);
  return ref;
}
const receipt=JSON.parse(await fs.readFile(receiptFile));
const recipe=await loadResearchLibraryRecipe(receipt.recipe);
const point=recipe.groups.find(g=>g.id==='ibex-core-required').points[receipt.coordinate];
assert.deepEqual(point.manifest,receipt.preparationManifest);
const previous=point.qualification;
const q=await read(previous);
const scope=await read(q.scope);
assert.equal(scope.condition.processCorner,'tt');
assert.equal(q.workflowCharacterization.processCorner,'tt');
const assembly=await read(receipt.preparation.assembly.manifest);
assert.equal(assembly.selection.variables.cell_height_tracks,Number(receipt.coordinate[1]));
assert.equal(assembly.selection.variables.vth0Scale,receipt.coordinate.endsWith('095')?0.95:1.05);
const measured=[];
for(const cell of assembly.selection.cells){
  const b=await read(cell.evidence.characterization);
  if(b.schemaVersion!=='acg.char-bridge-result.v1')continue;
  assert(b.accepted && b.code==='PASS');
  const raw=b.artifacts.characterizationConditionsCanonicalJson;
  assert.equal(createHash('sha256').update(raw).digest('hex'),b.artifacts.conditionsSha256);
  const t=JSON.parse(raw);
  assert.equal(t.modelSection,'tt');
  assert.equal(t.temperatureC,scope.condition.temperatureC);
  assert.equal(t.supplyVolts,scope.condition.vddV-scope.condition.vssV);
  assert.deepEqual(t.cells.map(c=>c.name),[cell.masterName]);
  measured.push({master:cell.masterName,conditions:b.artifacts.conditionsSha256});
}
assert.equal(measured.length,5,'Expected five bridge-characterized M02 cells');
q.workflowCharacterization.modelSection='tt';
if(officialBinding){
  const binding=JSON.parse(await fs.readFile(officialBinding));
  assert.equal(binding.point,receipt.coordinate);
  const registry=await read(binding.registry);
  const proof=await read(binding.proof);
  const prototype=await read(recipe.prototype);
  assert.deepEqual(proof.selectedLiberty,prototype.qualification.reference.liberty);
  assert.deepEqual(proof.condition,scope.condition);
  assert.deepEqual(registry.parserSources,q.workflowCharacterization.parserSources);
  assert.equal(registry.officialBaselines.length,1);
  assert.equal(registry.records.length,0);
  assert.deepEqual(registry.officialBaselines[0].selectedLiberty,proof.selectedLiberty);
  assert.deepEqual(registry.officialBaselines[0].expected,{sourceLiberty:proof.sourceLiberty,pdk:proof.pdk,condition:proof.condition});
  q.characterizationRegistry=binding.registry;
}
point.qualification=await publish('qualification',q);
const updated=await publish('recipe',recipe);
await loadResearchLibraryRecipe(updated);
console.log(JSON.stringify({point:receipt.coordinate,previous,qualification:point.qualification,recipe:updated,measured},null,2));
