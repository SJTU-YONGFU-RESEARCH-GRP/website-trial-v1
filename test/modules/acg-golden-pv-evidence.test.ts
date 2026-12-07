import { afterEach, describe, expect, it, vi } from 'vitest';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { readConfiguredGoldenPv, verifyGoldenPvReceipt, type GoldenPvConfiguration, type GoldenPvTrust } from '../../server/modules/acgCellgen/goldenPvEvidence';
const sha = (text: string) => createHash('sha256').update(text).digest('hex');
const roots: string[] = [];
afterEach(async () => { vi.restoreAllMocks(); await Promise.all(roots.splice(0).map(root => fs.rm(root, { recursive: true, force: true }))); });
// Test-only receipt bytes and injected checker: these tests do not execute native PV.
async function fixture() {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'golden-pv-test-')); roots.push(root);
  const write = async (relative: string, text: string) => { const filename = path.join(root, relative); await fs.mkdir(path.dirname(filename), { recursive: true }); await fs.writeFile(filename, text); return { path: filename, sha256: sha(text) }; };
  const driver = await write('driver.py', '# test-only driver');
  const cases: Record<string, unknown> = {}, configured: GoldenPvTrust['cases'] = [];
  for (const [index, key] of ['inv', 'nand2', 'xor3'].entries()) {
    const cell = `test_only_${key}`, expectedPorts = ['A', 'Y'];
    const gds = await write(`${key}/source.gds`, `test-only GDS ${key}`), reference = await write(`${key}/source.sp`, `test-only SPICE ${key}`);
    const normalizedReference = await write(`${key}/pv/sky130_lvs/reference.sp`, `test-only normalized ${key}`);
    const lvsdb = await write(`${key}/pv/sky130_lvs/lvs.lvsdb`, `test-only xref ${key}`);
    const extracted = await write(`${key}/pv/sky130_lvs/extracted.sp`, `test-only extracted ${key}`);
    const sourceHashes = { drcMr: sha('test-only mr'), drcFeol: sha('test-only feol'), lvsDeck: sha('test-only lvs') };
    const decks = [];
    for (const [i, id] of ['sky130A_mr', 'sky130A_feol'].entries()) {
      const report = await write(`${key}/pv/sky130_drc/${id}.lyrdb`, `<report-database><items></items></report-database>${index}`);
      decks.push({ id, deck_sha256: i ? sourceHashes.drcFeol : sourceHashes.drcMr, report: `/out/pv/sky130_drc/${id}.lyrdb`, report_sha256: report.sha256, status: 'PASS', marker_count: 0, groups: ['FEOL', 'BEOL', 'OFFGRID'] });
    }
    const summary = await write(`${key}/pv/pv_summary.json`, JSON.stringify({ schema_version: 2, pdk: 'sky130', cell, layout_topcell: cell, overall_status: 'PASS', pass: true, gds_hash: `sha256:${gds.sha256}`, source_netlist_hash: `sha256:${reference.sha256}`, drc: { gds_sha256: gds.sha256, coverage_schema: 'sky130.open-pdk-drc.v2', pass: true, status: 'PASS', marker_count: 0, exit_code: 0, decks }, lvs: { gds_sha256: gds.sha256, pass: true, status: 'PASS', exit_code: 0, deck_sha256: sourceHashes.lvsDeck, named_ports: { pass: true, expected: expectedPorts }, pin_bindings: { pass: true, mismatches: [] }, report: '/out/pv/sky130_lvs/lvs.lvsdb', extracted: '/out/pv/sky130_lvs/extracted.sp' } }));
    cases[key] = { cell, expectedPorts, gds, reference, normalizedReference, lvsdb, summary };
    configured.push({ key, cell, expectedPorts, gdsSha256: gds.sha256, referenceSha256: reference.sha256, extractedSha256: extracted.sha256, sourceHashes });
  }
  const trust: GoldenPvTrust = { schemaVersion: 'acg.pv.regression-trust.v1', imageId: 'a'.repeat(64), imageDigest: 'b'.repeat(64), driver, podman: driver, evidenceRoot: root, storageRoot: root, runRoot: root, xdgRuntimeDir: root, cases: configured };
  const receipt = { schemaVersion: 'acg.pv.pin-bindings-evidence.v1', imageId: trust.imageId, imageDigest: trust.imageDigest, driver, cases };
  const config: GoldenPvConfiguration = { receipt: await write('receipt.json', JSON.stringify(receipt)), trust: await write('trust.json', JSON.stringify(trust)) };
  return { root, config, trust, receipt, write };
}
describe('immutable three-golden checker receipt', () => {
  it('does not promote missing configuration or files into success', async () => {
    expect(await readConfiguredGoldenPv({})).toMatchObject({ available: false, cells: [] });
    const f = await fixture(); await fs.rm(f.config.receipt.path);
    expect(await verifyGoldenPvReceipt(f.config, async () => true)).toMatchObject({ available: false, cells: [] });
  });
  it('requires independent cross-reference verification and returns only public identities', async () => {
    const f = await fixture(); let observed = 0;
    const result = await verifyGoldenPvReceipt(f.config, async (_trust, cases) => { observed = cases.length; return true; });
    expect(observed).toBe(3); expect(result.available).toBe(true); expect(result.cells).toHaveLength(3);
    expect(result.cells.every(cell => cell.reports.length === 4)).toBe(true);
    expect(JSON.stringify(result)).not.toContain(f.root); expect(result.eligibleForCandidateQualification).toBe(false);
    expect((await verifyGoldenPvReceipt(f.config, async () => false)).available).toBe(false);
  });
  it('rejects changed report bytes and driver bytes before checker execution', async () => {
    const f = await fixture(); await fs.appendFile(path.join(f.root, 'inv/pv/sky130_drc/sky130A_mr.lyrdb'), 'tampered');
    let called = false;
    expect((await verifyGoldenPvReceipt(f.config, async () => { called = true; return true; })).available).toBe(false); expect(called).toBe(false);
    const second = await fixture(); await fs.appendFile(second.trust.driver.path, 'tampered');
    expect((await verifyGoldenPvReceipt(second.config, async () => true)).available).toBe(false);
  });
  it('rejects a receipt rebound to a different official source or fewer controls', async () => {
    const f = await fixture(); f.trust.cases[0].gdsSha256 = 'c'.repeat(64);
    f.config.trust = await f.write('trust.json', JSON.stringify(f.trust));
    expect((await verifyGoldenPvReceipt(f.config, async () => true)).available).toBe(false);
    f.trust.cases.pop(); f.config.trust = await f.write('trust.json', JSON.stringify(f.trust));
    expect((await verifyGoldenPvReceipt(f.config, async () => true)).available).toBe(false);
  });
  it('does not retain green evidence when bytes change during independent verification', async () => {
    const f = await fixture();
    const result = await verifyGoldenPvReceipt(f.config, async () => { await fs.appendFile(path.join(f.root, 'inv/source.gds'), 'changed during check'); return true; });
    expect(result).toMatchObject({ available: false, cells: [] });
  });
  it('keeps the default checker disabled without a private execution policy', async () => {
    const f = await fixture();
    expect((await verifyGoldenPvReceipt(f.config)).available).toBe(false);
    const result = await readConfiguredGoldenPv({ EDA_ACG_GOLDEN_PV_RECEIPT_PATH: f.config.receipt.path, EDA_ACG_GOLDEN_PV_RECEIPT_SHA256: f.config.receipt.sha256, EDA_ACG_GOLDEN_PV_TRUST_PATH: f.config.trust.path, EDA_ACG_GOLDEN_PV_TRUST_SHA256: f.config.trust.sha256 });
    expect(result.available).toBe(false); expect(result.reason).toContain('execution policy');
    f.config.execution = await f.write('malformed-execution.json', '{}');
    expect((await verifyGoldenPvReceipt(f.config)).available).toBe(false);
  });
  it('deduplicates concurrent configured reads without caching completed verification', async () => {
    const f = await fixture();
    const reads = vi.spyOn(fs, 'readFile');
    const execution = await f.write('execution-disabled.json', '{}');
    const environment = { EDA_ACG_GOLDEN_PV_EXECUTION_PATH: execution.path, EDA_ACG_GOLDEN_PV_EXECUTION_SHA256: execution.sha256, EDA_ACG_GOLDEN_PV_RECEIPT_PATH: f.config.receipt.path, EDA_ACG_GOLDEN_PV_RECEIPT_SHA256: f.config.receipt.sha256, EDA_ACG_GOLDEN_PV_TRUST_PATH: f.config.trust.path, EDA_ACG_GOLDEN_PV_TRUST_SHA256: f.config.trust.sha256 };
    await Promise.all([readConfiguredGoldenPv(environment), readConfiguredGoldenPv(environment)]);
    const first = reads.mock.calls.filter(call => call[0] === f.config.trust.path).length;
    expect(first).toBe(1);
    await readConfiguredGoldenPv(environment);
    expect(reads.mock.calls.filter(call => call[0] === f.config.trust.path).length).toBe(2);
  });

});
