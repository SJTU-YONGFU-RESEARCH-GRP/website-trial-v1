// Build the same candidate and staged plans as the Web interaction coordinator.
import fs from 'node:fs/promises';
import {parseArgs} from 'node:util';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { isDeepStrictEqual } from 'node:util';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { buildResearchLibraryBootstrap } from '../../server/modules/acgCellgen/researchLibraryBootstrap.ts';
import { loadResearchLibraryRecipe } from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';

const {values,positionals} = parseArgs({allowPositionals:true,options:{'qualification-binding':{type:'string'}}});
const [directory, output, supportFile] = positionals;
if (!output) throw new Error('Supply a constructed point-library directory and a new destination');
const root = await fs.realpath(directory);
const receiptPath = path.join(root, 'receipt.json');
const receiptBytes = await fs.readFile(receiptPath);
const receipt = JSON.parse(receiptBytes);
const point = receipt.coordinate;
if (!['h7-v095','h7-v105','h9-v095','h9-v105'].includes(point) ||
    receipt.preparation.status !== 'constructed' || receipt.preparation.items.length !== 8 ||
    receipt.preparation.items.some(item => item.status !== 'complete')) {
  throw new Error('Requires all eight completed cells from a measured coordinate');
}
const recipe = await loadResearchLibraryRecipe(receipt.recipe);
const group = recipe.groups.find(item => item.id === 'ibex-core-required');
const definition = group.points[point];
let qualification = definition.qualification;
let qualificationBinding;
if (values['qualification-binding']) {
  const file = await fs.realpath(values['qualification-binding']);
  const bytes = await fs.readFile(file);
  const binding = JSON.parse(bytes);
  const updated = await loadResearchLibraryRecipe(binding.recipe);
  const compatible = structuredClone(updated);
  for (const item of compatible.groups) {
    const prior = recipe.groups.find(group => group.id === item.id);
    for (const [id, config] of Object.entries(item.points)) {
      if (prior?.points[id]) config.qualification = prior.points[id].qualification;
    }
  }
  if (!isDeepStrictEqual(compatible, recipe)) throw new Error('Qualification recipe changes library preparation');
  qualification = updated.groups.find(item => item.id === group.id).points[point].qualification;
  qualificationBinding = {path:file,sha256:createHash('sha256').update(bytes).digest('hex')};
}
const assembly = receipt.preparation.assembly;
const manifestBytes = await verifiedFile(assembly.manifest);
if (!manifestBytes.equals(await fs.readFile(path.join(root,'export/library-manifest.json'))) ||
    !isDeepStrictEqual(definition.manifest, receipt.preparationManifest) ||
    !isDeepStrictEqual(definition.settings.assembly, receipt.settings.assembly)) {
  throw new Error('Library preparation differs from recipe or export');
}
const height = Number(point[1]);
const scale = point.endsWith('095') ? 0.95 : 1.05;
if (receipt.settings.scale !== scale) throw new Error('Coordinate and measured scale differ');
const destination = path.resolve(output);
await fs.mkdir(destination, {mode:0o700});
let prototype = recipe.prototype;
let support = null;
if (supportFile) {
  const supportBytes = await fs.readFile(supportFile);
  support = { path: await fs.realpath(supportFile), sha256:createHash('sha256').update(supportBytes).digest('hex') };
  const binding = JSON.parse(supportBytes);
  const source = JSON.parse((await verifiedFile(prototype)).toString('utf8'));
  const request = JSON.parse((await verifiedFile(binding.request)).toString('utf8'));
  if (!isDeepStrictEqual(binding.original, source.qualification.reference) ||
      !isDeepStrictEqual(binding.original, source.execution.reference) ||
      !isDeepStrictEqual(request.branches.reference, binding.original) ||
      !isDeepStrictEqual(request.branches.treatment.lef, assembly.lef) ||
      !isDeepStrictEqual(request.branches.treatment.liberty, assembly.liberty)) {
    throw new Error('Support view belongs to another reference or research library');
  }
  const original = (await verifiedFile(binding.original.lef)).toString('utf8');
  const annotated = (await verifiedFile(binding.derived)).toString('utf8');
  if (annotated === original || annotated.replace(/^  PROPERTY ACG_(?:SUPPORT_ROLE|RAILS) "[^"\n]+" ;\n/gm,'') !== original) {
    throw new Error('Support declarations changed reference LEF geometry or interface');
  }
  for (const ref of [binding.platformConfig,binding.clockLog,binding.commonGds]) await verifiedFile(ref);
  source.qualification.reference.lef = binding.derived;
  source.execution.reference.lef = binding.derived;
  const bytes = Buffer.from(JSON.stringify(source)+'\n');
  prototype = {path:path.join(destination,'reference-support-prototype.json'),sha256:createHash('sha256').update(bytes).digest('hex')};
  await fs.writeFile(prototype.path,bytes,{flag:'wx'});
}
const bootstrap = await buildResearchLibraryBootstrap({
  prototype, qualification, referenceGds:recipe.referenceGds,
  assembly, expectedVariables:{cell_height_tracks:height, vth0Scale:scale,
    pin_access_count:receipt.settings.pinAccessCount, pin_offset_phase:receipt.settings.pinOffsetPhase,
    tx_arrangement:receipt.settings.arrangement},
  expectedSite:definition.settings.assembly.expectedSite, nativeProfiles:definition.settings.nativeProfiles,
  templateId:'research-'+point, label:group.label, gds:definition.settings.assembly.gds,
  outputParent:await fs.realpath(destination), outputName:'plans'
});
const result = {point,receipt:{path:receiptPath,sha256:createHash('sha256').update(receiptBytes).digest('hex')},
  ...(support ? {support} : {}), ...(qualificationBinding ? {qualificationBinding} : {}),bootstrap};
await fs.writeFile(path.join(destination,'bootstrap.json'),JSON.stringify(result,null,2)+'\n',{flag:'wx'});
console.log(point, bootstrap.status, bootstrap.manifest.sha256);
