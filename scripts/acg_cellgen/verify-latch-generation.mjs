#!/usr/bin/env node
// Real LATCH_N declared-retained generation check.
//
// Runs the frozen declared-layout producer from the real v5 request in a temporary workspace, validates the output with
// the platform parser, and asserts the produced manifest/verification/GDS bytes are identical to the frozen evidence.
// Nothing is published and nothing is fetched from the network; the check fails closed on any byte drift.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { loadAcgExperimentalCatalog } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { parseRetainedLayoutOutput } from '../../server/modules/acgCellgen/retainedLayoutGeneration.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const V5 = '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const EVIDENCE = path.join(REPO, 'evidence/acg-m02-latch-generation-v1');
const PRODUCER = path.join(REPO, 'scripts/acg_cellgen/retained_layout_producer.py');
const shaFile = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');

const catalogPath = path.join(V5, 'experimental-catalog.json');
const catalog = await loadAcgExperimentalCatalog({ path: catalogPath, sha256: await shaFile(catalogPath) }, '/usr/bin/podman');
const entry = catalog.cells.get('ibex_latch_n_9t');
if (!entry) throw new Error('catalog lacks the latch cell');
const layout = entry.retained?.config?.layoutGeneration ?? entry.retainedLayout?.layoutGeneration;
if (!layout) throw new Error('retained latch cell lacks a declared layout generation binding');
const producerSha = await shaFile(PRODUCER);
if (producerSha !== layout.producer.sha256) throw new Error('producer bytes differ from the bound declared-layout producer');
const work = await fs.mkdtemp('/tmp/acg-latch-generation-check-');
await fs.mkdir(path.join(work, 'work'), { recursive: true });
await fs.copyFile(layout.request.path, path.join(work, 'work/layout-request.json'));
const result = await new Promise((resolve) => {
  const child = spawn('/usr/bin/python3', ['-B', PRODUCER, '--input', path.join(work, 'work/layout-request.json'), '--output', path.join(work, 'output/generation')], { cwd: work, stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (chunk) => { stderr += chunk.toString(); });
  child.on('close', (status) => resolve({ status, stderr }));
});
if (result.status !== 0) { console.error(result.stderr.slice(-2000)); process.exitCode = 1; }
else {
  const identity = { profile: 'sky130-legacy', cellName: entry.master, variables: { cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold', vth0Scale: 1 }, controls: { cell_height_tracks: 'unavailable', pin_access_count: 'unavailable', pin_offset_phase: 'unavailable', tx_arrangement: 'unavailable', vth0Scale: 'unavailable' }, imageDigest: '0'.repeat(64), nativeProfileSha256: '1'.repeat(64), sourceHashes: {} };
  const parsed = await parseRetainedLayoutOutput(work, identity);
  const produced = {
    generation: await shaFile(path.join(work, 'output/generation/route/research_hierarchical_latch.lvs1_manifest.json')),
    verification: await shaFile(path.join(work, 'output/generation/route/research_hierarchical_latch.verification.json')),
    gds: await shaFile(path.join(work, 'output/generation/gds/research_hierarchical_latch.gds')),
  };
  const frozen = {
    generation: await shaFile(path.join(EVIDENCE, 'research_hierarchical_latch.lvs1_manifest.json')),
    verification: await shaFile(path.join(EVIDENCE, 'research_hierarchical_latch.verification.json')),
    gds: await shaFile(path.join(EVIDENCE, 'research_hierarchical_latch.gds')),
  };
  const stable = JSON.stringify(produced) === JSON.stringify(frozen);
  console.log(JSON.stringify({ ok: stable, producerSha, stem: parsed.stem, audits: parsed.verification.audits, produced, frozen }, null, 2));
  if (!stable) process.exitCode = 1;
}
await fs.rm(work, { recursive: true, force: true }).catch(() => {});