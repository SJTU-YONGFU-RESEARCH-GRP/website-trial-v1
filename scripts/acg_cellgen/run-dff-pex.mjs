#!/usr/bin/env node
// Real parasitic-RC extraction for the retained 9T composed DFF_RESET layout.
//
// The M02 handoff records that the selected normalized DFF GDS never received an RC extraction
// (config `pex:null`, `extractionEvidence:null`, `liberty:null`). This harness runs the platform's real
// KPEX driver on the retained GDS + netlist with the platform PEX request builder and the same PEX
// toolchain bindings the tie cells use, and publishes the extraction evidence. No Liberty or
// sequential characterization is produced here; no qualification/Ibex/PPA is claimed.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { loadAcgExperimentalCatalog, catalogCellIdentity } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { buildPexRequest } from '../../server/modules/acgCellgen/charInputs.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const V5 = '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const CELL = process.env.M02_DFF_CELL || 'ibex_dff_reset_9t';
const OUT = process.env.M02_DFF_OUT || path.join(REPO, 'evidence/acg-m02-dff-reset-pex-v1');
const DONOR = JSON.parse(await fs.readFile(path.join(V5, '9t-tiehi/diagnostic-config.json'), 'utf8')); // real PEX toolchain bindings
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });

const catalogPath = path.join(V5, 'experimental-catalog.json');
const catalog = await loadAcgExperimentalCatalog({ path: catalogPath, sha256: await sha(catalogPath) }, '/usr/bin/podman');
const entry = catalog.cells.get(CELL);
if (!entry?.ref) throw new Error('catalog lacks ' + CELL);
const config = JSON.parse((await verifiedFile(entry.ref)).toString('utf8'));
const { identity } = catalogCellIdentity(catalog, CELL, 9, 1, 'fold', 1, 0);
if (!['research_composed_dff_reset', 'research_composed_dff_set', 'research_nand_dff_reset_v1', 'research_nand_dff_set_v1'].includes(identity.cellName)) throw new Error('unexpected DFF identity: ' + identity.cellName);
const pv = JSON.parse((await verifiedFile(config.cell.pv)).toString('utf8'));
const topcell = pv.topcell;
const ports = pv.lvs?.named_ports?.expected;
if (!topcell || !Array.isArray(ports) || !ports.length) throw new Error('PV summary lacks topcell/ports');
const substrate = 'VSS';

const work = await fs.mkdtemp('/tmp/acg-dff-pex-');
const outputDir = path.join(work, 'pex');
const bindings = {
  template: DONOR.charRuntime.pexTemplate,
  driver: DONOR.charRuntime.pexDriver,
  inventory: DONOR.charRuntime.pexInventory,
  interpreter: DONOR.charRuntime.pexInterpreter,
};
for (const value of [bindings.template, bindings.driver, bindings.inventory]) await verifiedFile(value);
const request = await buildPexRequest(bindings.template, config.cell.gds, topcell, ports, substrate);
const requestPath = path.join(work, 'pex-request.json');
await fs.writeFile(requestPath, JSON.stringify(request, null, 2) + '\n');

const started = Date.now();
// The real KPEX driver requires its own process group; start it detached like the platform worker does.
const result = await new Promise((resolve) => {
  const child = spawn(bindings.interpreter, [bindings.driver.path, '--input', requestPath, '--output', outputDir, '--timeout', '300'], { detached: true, stdio: ['ignore', 'pipe', 'pipe'] });
  let stdout = '', stderr = '';
  child.stdout.on('data', (chunk) => { stdout += chunk.toString(); });
  child.stderr.on('data', (chunk) => { stderr += chunk.toString(); });
  const timer = setTimeout(() => { try { process.kill(-child.pid, 'SIGKILL'); } catch {} }, 600_000);
  child.on('close', (status) => { clearTimeout(timer); resolve({ status, stdout, stderr }); });
});
const elapsedSeconds = (Date.now() - started) / 1000;
const extracted = path.join(outputDir, 'extracted.rc.spice');
const evidencePath = path.join(outputDir, 'extraction-evidence.json');
const exists = async (file) => fs.access(file).then(() => true, () => false);
const evidence = (await exists(evidencePath)) ? JSON.parse(await fs.readFile(evidencePath, 'utf8')) : null;
await fs.mkdir(OUT, { recursive: true });
// Publish the produced extraction bytes with the evidence so the record does not depend on the temporary workspace.
const published = {};
if (await exists(extracted)) {
  published.extracted = path.join(OUT, 'extracted.rc.spice');
  await fs.copyFile(extracted, published.extracted);
}
if (await exists(evidencePath)) {
  published.extractionEvidence = path.join(OUT, 'extraction-evidence.json');
  await fs.copyFile(evidencePath, published.extractionEvidence);
  const inventoryPath = path.join(outputDir, 'kpex-technology-inventory.json');
  if (await exists(inventoryPath)) { published.kpexTechnologyInventory = path.join(OUT, 'kpex-technology-inventory.json'); await fs.copyFile(inventoryPath, published.kpexTechnologyInventory); }
}
const receipt = {
  schemaVersion: 'acg.m02-dff-reset-pex-evidence.v1',
  scope: 'Real KPEX parasitic-RC extraction on the retained 9T composed DFF_RESET normalized GDS. No Liberty, no sequential characterization, no qualification, Ibex, PPA or foundry signoff is claimed.',
  cell: CELL,
  identity,
  config: entry.ref,
  pv: { ref: config.cell.pv, topcell, ports, overallStatus: pv.overall_status, pass: pv.pass },
  toolchain: {
    note: 'PEX template/driver/inventory/interpreter are the platform-bound tie-cell PEX toolchain; this run reuses the same real KPEX driver on the DFF layout.',
    template: bindings.template, driver: bindings.driver, inventory: bindings.inventory, interpreter: bindings.interpreter,
  },
  request: { ref: { path: (await exists(path.join(OUT, 'pex-request.json'))) ? (await fs.copyFile(requestPath, path.join(OUT, 'pex-request.json')), path.join(OUT, 'pex-request.json')) : requestPath, sha256: await sha(requestPath) }, data: request },
  execution: { exitCode: result.status, elapsedSeconds, stderrTail: (result.stderr ?? '').slice(-2000), stdoutTail: (result.stdout ?? '').slice(-2000) },
  outputs: {
    extracted: published.extracted ? await ref(published.extracted) : null,
    extractionEvidence: published.extractionEvidence ? await ref(published.extractionEvidence) : null,
    kpexTechnologyInventory: published.kpexTechnologyInventory ? await ref(published.kpexTechnologyInventory) : null,
  },
  extraction: evidence,
  createdAt: new Date().toISOString(),
};
const receiptPath = path.join(OUT, 'receipt.json');
await fs.writeFile(receiptPath, JSON.stringify(receipt, null, 2) + '\n');
const ok = result.status === 0 && Boolean(evidence) && evidence.status === 'PASS';
console.log(JSON.stringify({
  ok, exitCode: result.status, elapsedSeconds,
  evidenceStatus: evidence?.status ?? null, scope: evidence?.extractionScope ?? null,
  extractionSummary: evidence ? { status: evidence.status, scope: evidence.extractionScope, keys: Object.keys(evidence) } : null,
  extracted: receipt.outputs.extracted, receipt: await sha(receiptPath),
}, null, 2));
if (!ok) process.exitCode = 1;
