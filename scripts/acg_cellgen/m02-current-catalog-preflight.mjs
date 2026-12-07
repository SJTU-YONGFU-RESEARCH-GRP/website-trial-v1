import { readFileSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadAcgExperimentalCatalog } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { loadResearchLibraryRecipe } from '../../server/modules/acgCellgen/researchLibraryRecipe.ts';
import { researchLibraryPreflight } from '../../server/modules/acgCellgen/researchLibraryPreflight.ts';

const [catalogDir, baselineReceipt, output] = process.argv.slice(2);
if (!output) throw new Error('Supply catalog directory, historical loader receipt and new output file');
const ref = path => ({ path: resolve(path), sha256: createHash('sha256').update(readFileSync(path)).digest('hex') });
const baseline = JSON.parse(readFileSync(baselineReceipt));
const engines = baseline.engineSources.map(({ name, path }) => ({ name, ...ref(path) }));
const catalogRef = ref(join(catalogDir, 'experimental-catalog.json'));
const recipeRef = ref(join(catalogDir, 'recipe.json'));
const recipe = await loadResearchLibraryRecipe(recipeRef);
const catalog = await loadAcgExperimentalCatalog(catalogRef, '/usr/bin/podman');
const groups = [];
for (const group of recipe.groups) {
  const result = await researchLibraryPreflight(group, catalog, { arrangement: 'fold', count: 1, phase: 0 });
  groups.push({ coordinates: Object.keys(group.points), ready: result.ready, issues: result.issues });
}
for (const binding of [recipeRef, catalogRef, ...engines]) {
  if (ref(binding.path).sha256 !== binding.sha256) throw new Error('Input changed during preflight: ' + binding.path);
}
const receipt = {
  schemaVersion: 'acg.m02.current-catalog-preflight.v1', measuredAt: new Date().toISOString(),
  method: ref(fileURLToPath(import.meta.url)), historicalReceipt: ref(baselineReceipt),
  engines, catalog: catalogRef, recipe: recipeRef, cells: catalog.cells.size, groups,
  scope: 'Loaded configuration and evaluated real preflight. Cell execution and qualification are separate.'
};
writeFileSync(output, JSON.stringify(receipt, null, 2) + '\n', { flag: 'wx' });
console.log(JSON.stringify(groups.map(group => ({ coordinates: group.coordinates, ready: group.ready, issues: group.issues.length }))));
