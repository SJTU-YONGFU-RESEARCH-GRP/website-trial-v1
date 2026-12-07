import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';

/**
 * Declared LATCH_N characterization-stage output.
 *
 * The platform has no LibCharX latch flow. The transparent-latch class therefore uses the versioned
 * `latch_producer.py` (declared assembly of real prior measurements) and this parser turns its output into a
 * deterministic, self-checked stage result. Nothing here is a new measurement: the result explicitly carries
 * `declared: true`, the producer/request hashes and the producer's limitations (censored high-pulse threshold,
 * scoped diagnostic Liberty, no qualification/Ibex/PPA).
 */
export interface LatchCharResult {
  schemaVersion: 'acg.latch-char-result.v1';
  accepted: true;
  code: 'PASS';
  declared: true;
  kind: 'declared-latch-characterization';
  producer: { path: string; sha256: string };
  request: { path: string; sha256: string };
  records: number;
  liberty: { path: string; sha256: string };
  manifest: { path: string; sha256: string };
  pairedViews?: true;
  limitations: string[];
}

const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const read = async (file: string) => fs.readFile(file);
const ref = async (file: string) => ({ path: file, sha256: sha(await read(file)) });
const object = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
function check(value: unknown, message: string): asserts value { if (!value) throw new Error(message); }

export const latchPairedFiles = [
  ['directLiberty', 'direct', 'direct.lib', 'text/plain'],
  ['independentLiberty', 'independent', 'independent.lib', 'text/plain'],
  ['pathComparison', 'comparison', 'comparison.json', 'application/json'],
] as const;

export function verifyLatchComparison(manifest: Record<string, unknown>, comparison: Record<string, unknown>, hashes: Record<string, string>, request: string, pulse?: unknown) {
  const bindings = manifest.pathComparison, views = comparison.views, differences = comparison.relativeDifferences;
  check(object(bindings) && object(views) && object(comparison.request) && comparison.request.sha256 === request, 'Latch comparison request differs');
  for (const [role, key] of latchPairedFiles) {
    const binding = bindings[key], view = views[key];
    check(object(binding) && binding.sha256 === hashes[role], 'Latch comparison artifact differs');
    if (key !== 'comparison') check(object(view) && view.sha256 === hashes[role], 'Latch comparison view differs');
  }
  const measured = pulse !== undefined;
  if (measured) {
    const binding = comparison.measuredHighPulse;
    check(object(pulse) && object(binding) && typeof pulse.path === 'string' && typeof pulse.sha256 === 'string'
      && /^[0-9a-f]{64}$/.test(pulse.sha256) && binding.path === pulse.path && binding.sha256 === pulse.sha256,
      'Measured latch pulse source differs');
  }
  check(comparison.eligibleForFlow === false && Array.isArray(comparison.unmeasuredLimits)
    && (measured ? comparison.unmeasuredLimits.length === 0 : comparison.unmeasuredLimits.length === 1 && comparison.unmeasuredLimits[0] === 'pulse_G_high'), 'Unexpected latch measurement scope');
  check(object(differences) && Object.keys(differences).length === (measured ? 44 : 43) && Object.values(differences).every(
    v => typeof v === 'number' && v >= 0 && v <= 0.05), 'Incomplete paired latch measurements');
  const records = comparison.pathRecords;
  check(object(records) && object(records.direct) && object(records.independent), 'Missing latch measurement records');
  const direct = records.direct, independent = records.independent;
  check(Object.keys(direct).length === 44 && Object.keys(independent).length === 44, 'Incomplete latch records');
  let pulses = 0;
  for (const [key, a] of Object.entries(direct)) {
    const b = independent[key], metric = JSON.parse(key);
    check(object(a) && object(b) && typeof a.unit === 'string' && a.unit === b.unit &&
      typeof a.value === 'number' && typeof b.value === 'number' && Number.isFinite(a.value) && Number.isFinite(b.value),
      'Incompatible latch observations');
    if (metric[0] === 'constraint' && metric[1] === 'pulse_G_high') {
      pulses++;
      if (!measured) {
        check(!Object.hasOwn(differences,key), 'Censored pulse listed as measured');
        continue;
      }
      check(a.unit === 's' && a.value > 0 && b.value > 0,'Invalid measured latch pulse values');
    }
    const scale = Math.max(Math.abs(a.value),Math.abs(b.value));
    const relative = scale ? Math.abs(a.value-b.value)/scale : 0;
    check(relative === differences[key], 'Reported latch difference does not match independent observations');
  }
  check(pulses === 1, 'Missing high pulse record');
}

/** Validate one LATCH_N producer workspace and return the declared stage result. */
export async function parseLatchCharOutput(workspace: string, expected: { producerPath?: string; producerSha256: string; requestSha256: string }): Promise<LatchCharResult> {
  const root = path.join(workspace, 'output/acg-char-bridge');
  for (const file of ['result.json', 'candidate.lib', 'manifest.json']) await fs.access(path.join(root, file));
  const resultBytes = await read(path.join(root, 'result.json'));
  const result: unknown = JSON.parse(resultBytes.toString('utf8'));
  check(object(result), 'Invalid latch producer result');
  check(result.status === 'SCOPED_DIAGNOSTIC_LIBERTY_READY', 'Latch producer did not complete');
  check(Array.isArray(result.missing) && result.missing.length === 0, 'Latch producer result has missing records');
  check(object(result.records) && Object.keys(result.records).length > 0, 'Latch producer result has no records');
  check(typeof result.liberty === 'string' && result.liberty.trim().length > 0, 'Latch producer result has no Liberty');
  const libertyBytes = await read(path.join(root, 'candidate.lib'));
  check(libertyBytes.toString('utf8') === result.liberty, 'Latch Liberty differs from producer result');
  const manifestPath = path.join(root, 'manifest.json');
  const manifest: unknown = JSON.parse((await read(manifestPath)).toString('utf8'));
  check(object(manifest), 'Invalid latch producer manifest');
  check(manifest.schemaVersion === 'acg.latch-producer-manifest.v1', 'Invalid latch producer manifest schema');
  check(object(manifest.outputs) && object(manifest.outputs.liberty) && object(manifest.outputs.result), 'Latch manifest lacks outputs');
  const outputs = manifest.outputs as Record<string, { path?: unknown; sha256?: unknown }>;
  check(outputs.liberty.sha256 === sha(libertyBytes), 'Latch manifest Liberty hash differs');
  check(outputs.result.sha256 === sha(resultBytes), 'Latch manifest result hash differs');
  check(object(manifest.producer) && manifest.producer.sha256 === expected.producerSha256, 'Latch producer hash differs from the bound producer');
  if (expected.producerPath) check(manifest.producer.path === expected.producerPath, 'Latch producer path differs from the bound producer');
  check(object(manifest.inputRequest) && manifest.inputRequest.sha256 === expected.requestSha256, 'Latch request hash differs from the bound request');
  check(Array.isArray(manifest.limitations) && manifest.limitations.length > 0 && manifest.limitations.every((item) => typeof item === 'string'), 'Latch manifest lacks limitations');
  const limitations = manifest.limitations as string[];
  const liberty = libertyBytes.toString('utf8');
  const requestBytes = await read(path.join(workspace, 'input/latch-request.json'));
  check(sha(requestBytes) === expected.requestSha256, 'Latch input request hash differs');
  const request: unknown = JSON.parse(requestBytes.toString('utf8'));
  check(object(request) && typeof request.cellName === 'string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(request.cellName), 'Invalid requested latch cell name');
  const measured = request.measuredHighPulse !== undefined;
  const scope = measured ? /high-pulse limit measured/i : /censored/i;
  check(limitations.some(item => scope.test(item)) && limitations.some(item => /qualification/i.test(item)),
    'Latch limitations do not record censoring or measured scope and qualification limits');
  if (measured) {
    const sources = manifest.measurementSources;
    const binding = object(sources) && sources.measuredHighPulse;
    check(object(binding) && object(request.measuredHighPulse) && binding.sha256 === request.measuredHighPulse.sha256
      && binding.path === request.measuredHighPulse.path && object(manifest.pathComparison), 'Missing measured latch source or paired views');
  }
  const cells = [...liberty.replace(/\/\*[\s\S]*?\*\//g, '').matchAll(/\bcell\s*\(\s*"?([A-Za-z_][A-Za-z0-9_$]*)"?\s*\)\s*\{/g)];
  check(cells.length === 1 && cells[0][1] === request.cellName && manifest.cellName === request.cellName,
    'Latch Liberty does not declare the requested latch cell');
  check(/leakage_power\s*\(/.test(liberty) || /leakage_power\s*:/.test(liberty) || /cell_leakage_power/.test(liberty), 'Latch Liberty lacks leakage power');
  if (manifest.pathComparison !== undefined) {
    const hashes: Record<string,string> = {};
    for (const [role,,file] of latchPairedFiles) hashes[role] = sha(await read(path.join(root,'paired',file)));
    const comparison = JSON.parse(await fs.readFile(path.join(root,'paired/comparison.json'),'utf8'));
    verifyLatchComparison(manifest,comparison,hashes,expected.requestSha256,request.measuredHighPulse);
  }
  const declared: LatchCharResult = {
    schemaVersion: 'acg.latch-char-result.v1',
    accepted: true,
    code: 'PASS',
    declared: true,
    kind: 'declared-latch-characterization',
    producer: { path: expected.producerPath ?? '/home/duhaochen/website-trial-v1/scripts/acg_cellgen/latch_producer.py', sha256: expected.producerSha256 },
    request: { path: path.join(workspace, 'input/latch-request.json'), sha256: expected.requestSha256 },
    records: Object.keys(result.records).length,
    liberty: await ref(path.join(root, 'candidate.lib')),
    manifest: await ref(manifestPath),
    ...(manifest.pathComparison !== undefined ? {pairedViews: true as const} : {}),
    limitations,
  };
  const declaredPath = path.join(root, 'declared-result.json');
  await fs.writeFile(declaredPath, JSON.stringify(declared, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
  return declared;
}
