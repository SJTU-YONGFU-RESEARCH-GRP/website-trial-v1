import path from 'node:path';
import fs from 'node:fs/promises';
import { verifiedFile } from './diagnosticConfig.ts';
import { createHash } from 'node:crypto';
import type { JobPlanV1, PlannedStepV1 } from '../../../shared/contracts/v1.ts';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';

/** Declared retained-layout generation source (stateful classes without a native-MR input). */
export interface RetainedLayoutRef { path: string; sha256: string }
export interface RetainedLayoutBinding {
  producer: RetainedLayoutRef;
  request: RetainedLayoutRef;
  cell: { master: string; subckt: string; netlist: RetainedLayoutRef; gds: RetainedLayoutRef; lef: RetainedLayoutRef; lefEvidence: RetainedLayoutRef; pv: RetainedLayoutRef; pex: RetainedLayoutRef; extractionEvidence: RetainedLayoutRef };
}
export interface RetainedLayoutVerification { schemaVersion: 'acg.retained-layout-verification.v1'; master: string; subckt: string; hard_gate_pass: true; nativeGeneration: false; audits: Record<string, boolean>; limitations: string[] }

const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const object = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
function check(value: unknown, message: string): asserts value { if (!value) throw new Error(message); }

/** Workspace inputs for the single declared-layout step: the administrator-supplied request is verified before staging. */
export async function buildRetainedLayoutInputs(binding: RetainedLayoutBinding) {
  const content = await verifiedFile(binding.request, 1024 * 1024);
  return [{ relativePath: 'layout-request.json', role: 'acg-retained-layout-request', content, sha256: binding.request.sha256 }];
}

/** The generation stage is one host step: authenticate every bound source and materialize the declared layout. */
export function buildRetainedLayoutPlan(input: { identity: AcgCellgenIdentity; binding: RetainedLayoutBinding; workspace: string; toolConfigurationId: string; executablePath: string; timeoutSeconds: number }): JobPlanV1 {
  check(path.isAbsolute(input.workspace) && path.isAbsolute(input.executablePath) && path.isAbsolute(input.binding.producer.path), 'Declared layout paths must be server configured');
  check(input.binding.cell.master === input.identity.cellName, 'Declared layout master differs from the identity');
  const timeoutSeconds = Math.max(120, Math.min(1800, Math.trunc(input.timeoutSeconds)));
  const step: PlannedStepV1 = {
    id: 'generate', name: 'Materialize declared retained layout', description: 'Declared retained research layout (no native MR synthesis)', required: true, weight: 1,
    inputRoles: [], outputRoles: [],
    process: {
      toolConfigurationId: input.toolConfigurationId, executableDisplay: input.executablePath,
      argv: [input.binding.producer.path, '--input', 'input/layout-request.json', '--output', 'output/generation'],
      cwdRelative: '.', environmentNames: [], timeoutSeconds,
      expectedOutputs: [`output/generation/route/${input.identity.cellName}.lvs1_manifest.json`, `output/generation/route/${input.identity.cellName}.verification.json`, `output/generation/gds/${input.identity.cellName}.gds`],
    },
  };
  return { schemaVersion: 'eda.job-plan.v1', capabilityVersion: 'acg.cellgen.native.v1', steps: [step], sweep: null, warnings: ['Declared retained layout; not native synthesis.'] };
}

/** Validate the declared-layout workspace and return the routed stem. */
export async function parseRetainedLayoutOutput(workspace: string, identity: AcgCellgenIdentity): Promise<{ stem: string; verification: RetainedLayoutVerification }> {
  const root = path.join(workspace, 'output/generation');
  const route = path.join(root, 'route'), gdsDir = path.join(root, 'gds');
  check(path.isAbsolute(workspace), 'Unsafe declared layout workspace');
  await fs.access(route);
  await fs.access(gdsDir);
  const names = (await fs.readdir(route)).filter((name) => /^[A-Za-z0-9_.-]+\.lvs1_manifest\.json$/.test(name));
  check(names.length === 1, 'Expected exactly one declared routed manifest');
  const stem = names[0]!.slice(0, -'.lvs1_manifest.json'.length);
  const manifestBytes = await fs.readFile(path.join(route, names[0]!));
  const manifest: unknown = JSON.parse(manifestBytes.toString('utf8'));
  check(object(manifest), 'Invalid declared routed manifest');
  check(manifest.mode === 'routed' && manifest.schema_version === 1 && manifest.technology === 'sky130' && manifest.topcell === identity.cellName, 'Invalid declared routed manifest');
  check(object(manifest.provenance) && manifest.provenance.nativeGeneration === false && manifest.provenance.producerSchema === 'acg.retained-layout.v1', 'Declared layout provenance differs');
  const gdsBytes = await fs.readFile(path.join(gdsDir, `${stem}.gds`));
  check(manifest.gdsSha256 === sha(gdsBytes) && gdsBytes.length >= 100 && gdsBytes.readUInt32BE(0) === 0x00060002, 'Declared layout GDS differs');
  const verification: unknown = JSON.parse((await fs.readFile(path.join(route, `${stem}.verification.json`))).toString('utf8'));
  check(object(verification) && verification.schemaVersion === 'acg.retained-layout-verification.v1', 'Invalid declared layout verification');
  check(verification.hard_gate_pass === true && verification.nativeGeneration === false, 'Declared layout verification hard gate failed');
  check(verification.master === identity.cellName && object(verification.audits), 'Declared layout verification differs');
  const audits = verification.audits as Record<string, unknown>;
  for (const name of ['gdsHeaderValid', 'netlistDeclaresSubckt', 'pvPass', 'lefEvidenceSubcktMatches', 'extractionScopeParasiticRcPass']) check(audits[name] === true, 'Declared layout audit failed: ' + name);
  check(Array.isArray(verification.limitations) && verification.limitations.length > 0, 'Declared layout limitations missing');
  return { stem, verification: verification as unknown as RetainedLayoutVerification };
}

/** Published artifact set for the declared generation stage. */
export function retainedLayoutGenerationArtifacts(identity: AcgCellgenIdentity) {
  const stem = identity.cellName;
  return [
    { role: 'generation', relativePath: `output/generation/route/${stem}.lvs1_manifest.json`, mediaType: 'application/json', required: true, publish: false },
    { role: 'generation-verification', relativePath: `output/generation/route/${stem}.verification.json`, mediaType: 'application/json', required: true, publish: false },
    { role: 'gds', relativePath: `output/generation/gds/${stem}.gds`, mediaType: 'application/octet-stream', required: true, publish: false },
  ];
}
