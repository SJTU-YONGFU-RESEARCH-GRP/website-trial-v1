// Run with node --import tsx. Input paths select the four exact web releases.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { link, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { dirname, join, resolve } from 'node:path';
import { loadCandidateConfiguration } from '../../server/modules/acgCellgen/candidateConfig.ts';

const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const coordinates = ['h7-v095', 'h7-v105', 'h9-v095', 'h9-v105'];
const [destination, ...releaseFiles] = process.argv.slice(2);
assert.ok(destination && releaseFiles.length === coordinates.length,
  'Expected output directory and four web-qualification.json files');

const selected = new Map();
for (const file of releaseFiles) {
  const release = JSON.parse(await readFile(file));
  const input = JSON.parse(await readFile(join(dirname(file), 'web-plan', 'managed-input.json')));
  assert.equal(input.point, release.coordinate);
  assert.deepEqual(input.receipt, release.library);
  assert.equal(digest(await readFile(input.receipt.path)), input.receipt.sha256);
  assert.ok(coordinates.includes(input.point) && !selected.has(input.point), 'Missing or duplicate coordinate');
  const config = await loadCandidateConfiguration(input.supportedCandidateConfig);
  assert.equal(config.templates.length, 1);
  const [template] = config.templates;
  assert.equal(template.id, 'research-' + input.point);
  assert.deepEqual(template.supportPackage.plan, input.supportedPlan);
  const tracks = input.point[1];
  const scale = Number(input.point.slice(4)) / 100;
  selected.set(input.point, { ...template, label: `M02 Ibex · ${tracks}T · Vth ×${scale.toFixed(2)}` });
}

const templates = coordinates.map(point => selected.get(point));
const group = { id: 'm02-four-coordinate', label: 'M02 four-coordinate comparison',
  templates: Object.fromEntries(coordinates.map(point => [point, selected.get(point).id])) };
const bytes = JSON.stringify({ schemaVersion: 'acg.candidate-config.v1', templates, interactionGroups: [group] }, null, 2) + '\n';
const sha256 = digest(bytes);
const output = resolve(destination, 'site-candidate-config-' + sha256 + '.json');
const temporary = await mkdtemp(join(resolve(destination), '.m02-site-config-'));
try {
  const staged = join(temporary, 'config.json');
  await writeFile(staged, bytes);
  await loadCandidateConfiguration({ path: staged, sha256 });
  try {
    await link(staged, output);
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  await loadCandidateConfiguration({ path: output, sha256 });
  console.log(JSON.stringify({ path: output, sha256, templates: templates.map(t => t.id) }));
} finally {
  await rm(temporary, { recursive: true, force: true });
}
