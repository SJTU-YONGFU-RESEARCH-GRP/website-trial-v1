import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {verifiedFile} from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import {assembleCandidate, candidateLibertyProjection} from '../../server/modules/acgCellgen/candidateAssembly.ts';
import {assembleCandidateGds} from '../../server/modules/acgCellgen/candidateGdsAssembly.ts';

const [originalReceipt, replacementDirectory, destination] = process.argv.slice(2);
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const read = async file => JSON.parse(await fs.readFile(file));
const reference = async file => ({path:await fs.realpath(file),sha256:hash(await fs.readFile(file))});
const load = async binding => JSON.parse(await verifiedFile(binding));
const original = await read(originalReceipt);
const proof = await read(path.join(replacementDirectory,'verified.json'));
const item = await load(proof.libraryItem);
const workflow = await load(proof.workflow);
const source = original.preparation.assembly;
const base = await load(source.manifest);
assert.equal(original.preparation.status,'constructed');
assert.equal(item.coordinate,original.coordinate);
assert.equal(workflow.workflow.id,item.workflowId);
assert.equal(item.binding.workflowId,item.workflowId);
assert.equal(item.binding.liberty.sha256,proof.stored.liberty.sha256);
assert.deepEqual(base.selection.variables,workflow.identity.variables);
assert.equal(base.selection.profile,workflow.identity.profile);
const master = item.binding.masterName;
const originalCell = base.selection.cells.filter(c=>c.masterName===master);
assert.equal(originalCell.length,1);
assert.notEqual(originalCell[0].gds.sha256,proof.stored.gds.sha256);
const required = base.requiredMasters;
assert.equal(required.length,8);
assert.deepEqual([...required].sort(),base.selection.cells.map(c=>c.masterName).sort());
const out = path.resolve(destination);
await fs.mkdir(out,{recursive:true,mode:0o700});
const retained = base.selection.cells.filter(c=>c.masterName!==master);
const gds = await assembleCandidateGds({...original.settings.assembly.gds,
  baselineGds:retained.map(c=>c.gds),candidates:[{master,gds:proof.stored.gds}],
  requiredMasters:required,outputParent:out,outputName:'layout'});
const profile = base.selection.profile;
const lib = await assembleCandidate({baseline:{profile,liberty:source.liberty,lef:source.lef},
  candidates:[{master,profile,liberty:proof.stored.liberty,lef:proof.stored.lef,operation:'replace'}],
  requiredMasters:required,expectedSite:base.expectedSite,commonGds:gds.commonGds,
  outputParent:out,outputName:'library'});
const [prior, single, merged] = await Promise.all([source.liberty,proof.stored.liberty,lib.liberty].map(candidateLibertyProjection));
const materials = {};
const macro = (text,name) => {
  const start = new RegExp('^MACRO[ \\t]+'+name+'[ \\t]*$','gm');
  const end = new RegExp('^END[ \\t]+'+name+'[ \\t]*$','gm');
  const matches = [...text.matchAll(start)], ends = [...text.matchAll(end)];
  assert.equal(matches.length,1); assert.equal(ends.length,1);
  assert(ends[0].index>matches[0].index);
  return text.slice(matches[0].index,ends[0].index+ends[0][0].length);
};
const [oldLef,newLef,mergedLef] = await Promise.all([source.lef,proof.stored.lef,lib.lef].map(async r=>(await verifiedFile(r)).toString()));
for (const name of required) {
  const replaced = name===master;
  assert.equal(merged.cells[name],(replaced?single:prior).cells[name]);
  assert.equal(macro(mergedLef,name),macro(replaced?newLef:oldLef,name));
  materials[name]={libertyBody:hash(merged.cells[name]),lefMacro:hash(macro(mergedLef,name))};
}
const report={scope:'Isolated assembly using published cells from separate workflow runs',source:source.manifest,
  item:proof.libraryItem,master,materials,physicalAudit:gds.evidence,physicalManifest:gds.manifest,
  layout:gds.commonGds,lef:lib.lef,liberty:lib.liberty,libraryManifest:await reference(path.join(lib.directory,'manifest.json'))};
const reportPath=path.join(out,'receipt.json');
try { await fs.writeFile(reportPath,JSON.stringify(report,null,2)+'\n',{flag:'wx'}); }
catch (error) { if(error.code!=='EEXIST') throw error; assert.deepEqual(await read(reportPath),report); }
console.log(reportPath);
