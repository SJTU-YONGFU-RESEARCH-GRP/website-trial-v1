import fs from 'node:fs/promises';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { runGoldenPvExecution } from './goldenPvExecution.ts';
import type { AcgGoldenPvView } from '../../../shared/contracts/acgGoldenPv.ts';
const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const hashPattern = /^[a-f0-9]{64}$/;
interface Ref { path: string; sha256: string }
interface GoldenCase { summary: Ref; lvsdb: Ref; reference: Ref; normalizedReference: Ref; gds: Ref; cell: string; expectedPorts: string[] }
interface Receipt { schemaVersion: string; imageId: string; imageDigest: string; driver: Ref; cases: Record<string, GoldenCase> }
export interface GoldenPvTrust {
  schemaVersion: 'acg.pv.regression-trust.v1'; imageId: string; imageDigest: string; driver: Ref; podman: Ref;
  evidenceRoot: string; storageRoot: string; runRoot: string; xdgRuntimeDir: string;
  cases: { key: string; cell: string; expectedPorts: string[]; gdsSha256: string; referenceSha256: string; extractedSha256: string; sourceHashes: { drcMr: string; drcFeol: string; lvsDeck: string } }[];
}
export interface GoldenPvConfiguration { receipt: Ref; trust: Ref; execution?: Ref }
interface CheckCase { cell: string; expectedPorts: string[]; lvsdb: string; reference: string; extracted: string; drc: string[]; sources: Ref[] }
export type GoldenPvChecker = (trust: GoldenPvTrust, cases: CheckCase[], execution?: Ref) => Promise<boolean>;
const inFlight = new Map<string, Promise<AcgGoldenPvView>>();
const unavailable = (reason: string): AcgGoldenPvView => ({ available: false, reason, scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] });
async function bytes(ref: Ref): Promise<Buffer> {
  if (!ref || !path.isAbsolute(ref.path) || /[:\n\r]/.test(ref.path) || !hashPattern.test(ref.sha256) || await fs.realpath(ref.path) !== ref.path) throw new Error('Unbound evidence file');
  const stat = await fs.stat(ref.path);
  if (!stat.isFile() || stat.size > 128 * 1024 * 1024) throw new Error('Invalid evidence file');
  const data = await fs.readFile(ref.path);
  if (sha(data) !== ref.sha256) throw new Error('Evidence hash differs');
  return data;
}
function inside(root: string, filename: string): boolean { const relative = path.relative(root, filename); return relative !== '' && !relative.startsWith('..') && !path.isAbsolute(relative); }
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
/** Runs the pinned strengthened driver against real immutable LVSDBs, not receipt PASS fields. */
export const checkGoldenPvCrossReferences: GoldenPvChecker = (trust, cases, execution) => runGoldenPvExecution(trust, cases, execution);
export async function verifyGoldenPvReceipt(configuration: GoldenPvConfiguration, checker: GoldenPvChecker = checkGoldenPvCrossReferences): Promise<AcgGoldenPvView> {
  try {
    const trust = JSON.parse((await bytes(configuration.trust)).toString('utf8')) as GoldenPvTrust;
    const receipt = JSON.parse((await bytes(configuration.receipt)).toString('utf8')) as Receipt;
    if (trust.schemaVersion !== 'acg.pv.regression-trust.v1' || receipt.schemaVersion !== 'acg.pv.pin-bindings-evidence.v1' || !hashPattern.test(trust.imageId) || !hashPattern.test(trust.imageDigest) || receipt.imageId !== trust.imageId || receipt.imageDigest !== trust.imageDigest || !same(receipt.driver, trust.driver)) throw new Error('Unbound receipt identity');
    if (!Array.isArray(trust.cases) || trust.cases.length !== 3 || new Set(trust.cases.map(c => c.key)).size !== 3 || new Set(trust.cases.map(c => c.cell)).size !== 3) throw new Error('Exactly three configured official controls required');
    if (!path.isAbsolute(trust.evidenceRoot) || await fs.realpath(trust.evidenceRoot) !== trust.evidenceRoot || !inside(trust.evidenceRoot, trust.driver.path)) throw new Error('Unbound evidence root');
    await bytes(trust.driver);
    const checks: CheckCase[] = [], files: Ref[] = [configuration.receipt, configuration.trust, trust.driver, trust.podman];
    const cells: AcgGoldenPvView['cells'] = [];
    for (const expected of trust.cases) {
      const item = receipt.cases[expected.key];
      if (!item || item.cell !== expected.cell || !same(item.expectedPorts, expected.expectedPorts) || !Array.isArray(expected.expectedPorts) || !expected.expectedPorts.length || new Set(expected.expectedPorts.map(p => p.toLowerCase())).size !== expected.expectedPorts.length || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(item.cell) || item.gds.sha256 !== expected.gdsSha256 || item.reference.sha256 !== expected.referenceSha256) throw new Error('Official control source identity differs');
      for (const ref of [item.summary, item.lvsdb, item.reference, item.normalizedReference, item.gds]) { await bytes(ref); files.push(ref); }
      if (![item.summary, item.lvsdb, item.normalizedReference].every(ref => inside(trust.evidenceRoot, ref.path))) throw new Error('Reports outside bound evidence root');
      const summary = JSON.parse((await bytes(item.summary)).toString('utf8'));
      const drc = summary.drc, lvs = summary.lvs;
      if (summary.schema_version !== 2 || summary.pdk !== 'sky130' || summary.cell !== item.cell || summary.layout_topcell !== item.cell || summary.overall_status !== 'PASS' || summary.pass !== true || summary.gds_hash !== `sha256:${item.gds.sha256}` || summary.source_netlist_hash !== `sha256:${item.reference.sha256}` || drc?.gds_sha256 !== item.gds.sha256 || lvs?.gds_sha256 !== item.gds.sha256) throw new Error('PV summary source binding differs');
      if (drc.coverage_schema !== 'sky130.open-pdk-drc.v2' || drc.pass !== true || drc.status !== 'PASS' || drc.marker_count !== 0 || drc.exit_code !== 0 || lvs.pass !== true || lvs.status !== 'PASS' || lvs.exit_code !== 0 || lvs.deck_sha256 !== expected.sourceHashes.lvsDeck || lvs.named_ports?.pass !== true || !same(lvs.named_ports.expected, expected.expectedPorts) || lvs.pin_bindings?.pass !== true || !same(lvs.pin_bindings.mismatches, [])) throw new Error('PV checks are incomplete');
      if (!Array.isArray(drc.decks) || drc.decks.length !== 2) throw new Error('Both native DRC decks required');
      const reports = [{ role: 'pv-summary', sha256: item.summary.sha256 }, { role: 'lvs-database', sha256: item.lvsdb.sha256 }], drcPaths: string[] = [], drcRefs: Ref[] = [];
      for (const [index, name] of ['sky130A_mr', 'sky130A_feol'].entries()) {
        const deck = drc.decks[index], expectedHash = index === 0 ? expected.sourceHashes.drcMr : expected.sourceHashes.drcFeol;
        if (!hashPattern.test(expectedHash) || deck.id !== name || deck.deck_sha256 !== expectedHash || deck.status !== 'PASS' || deck.marker_count !== 0 || !same(deck.groups, ['FEOL', 'BEOL', 'OFFGRID']) || deck.report !== `/out/pv/sky130_drc/${name}.lyrdb`) throw new Error('DRC identity or coverage differs');
        const ref = { path: path.join(path.dirname(item.summary.path), 'sky130_drc', `${name}.lyrdb`), sha256: deck.report_sha256 };
        await bytes(ref); files.push(ref); drcRefs.push(ref); drcPaths.push(ref.path); reports.push({ role: name, sha256: ref.sha256 });
      }
      const extracted = path.join(path.dirname(item.lvsdb.path), 'extracted.sp');
      const extractedRef = { path: extracted, sha256: expected.extractedSha256 }; await bytes(extractedRef); files.push(extractedRef);
      if (lvs.report !== '/out/pv/sky130_lvs/lvs.lvsdb' || lvs.extracted !== '/out/pv/sky130_lvs/extracted.sp') throw new Error('LVS report identity differs');
      checks.push({ cell: item.cell, expectedPorts: expected.expectedPorts, lvsdb: item.lvsdb.path, reference: item.normalizedReference.path, extracted, drc: drcPaths, sources: [item.lvsdb, item.normalizedReference, extractedRef, ...drcRefs] });
      cells.push({ cellName: item.cell, status: 'PASS', namedPortsVerified: true, pinBindingsVerified: true, reports, sourceHashes: { gds: item.gds.sha256, reference: item.reference.sha256, normalizedReference: item.normalizedReference.sha256, ...expected.sourceHashes } });
    }
    if (!await checker(trust, checks, configuration.execution)) throw new Error('Independent named-port, pin cross-reference or DRC verification failed');
    for (const ref of files) await bytes(ref);
    return { available: true, reason: null, scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, receiptSha256: configuration.receipt.sha256, driverSha256: trust.driver.sha256, imageDigest: `sha256:${trust.imageDigest}`, cells };
  } catch { return unavailable('The configured three-golden checker receipt, source identities, native reports or independent pin cross-reference could not be verified.'); }
}
export async function readConfiguredGoldenPv(environment: NodeJS.ProcessEnv = process.env): Promise<AcgGoldenPvView> {
  const receiptPath = environment.EDA_ACG_GOLDEN_PV_RECEIPT_PATH, receiptHash = environment.EDA_ACG_GOLDEN_PV_RECEIPT_SHA256;
  const trustPath = environment.EDA_ACG_GOLDEN_PV_TRUST_PATH, trustHash = environment.EDA_ACG_GOLDEN_PV_TRUST_SHA256;
  if (!receiptPath || !receiptHash || !trustPath || !trustHash) return unavailable('No immutable administrator-configured three-golden PV checker receipt and trust manifest are available.');
  const executionPath = environment.EDA_ACG_GOLDEN_PV_EXECUTION_PATH, executionHash = environment.EDA_ACG_GOLDEN_PV_EXECUTION_SHA256;
  if (!executionPath || !executionHash) return unavailable('No immutable administrator-configured golden execution policy is available; native checks are disabled.');
  const configuration = { receipt: { path: receiptPath, sha256: receiptHash }, trust: { path: trustPath, sha256: trustHash }, execution: { path: executionPath, sha256: executionHash } };
  const key = JSON.stringify(configuration);
  const pending = inFlight.get(key);
  if (pending) return pending;
  const result = verifyGoldenPvReceipt(configuration).finally(() => { inFlight.delete(key); });
  inFlight.set(key, result);
  return result;
}
