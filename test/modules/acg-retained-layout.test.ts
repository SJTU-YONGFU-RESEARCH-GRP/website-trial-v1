import { createHash } from 'node:crypto';
import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import { buildRetainedLayoutPlan, parseRetainedLayoutOutput, retainedLayoutGenerationArtifacts } from '../../server/modules/acgCellgen/retainedLayoutGeneration.ts';

const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const identity = { profile: 'sky130-legacy', cellName: 'research_hierarchical_latch', variables: {}, controls: {}, imageDigest: '', nativeProfileSha256: '', sourceHashes: {} } as never;
const dirs: string[] = [];
afterEach(async () => { for (const dir of dirs.splice(0)) await rm(dir, { recursive: true, force: true }); });

async function workspace(options: { audit?: boolean } = {}) {
  const root = await mkdtemp(path.join(os.tmpdir(), 'acg-retained-layout-test-'));
  dirs.push(root);
  const route = path.join(root, 'output/generation/route'), gdsDir = path.join(root, 'output/generation/gds');
  await mkdir(route, { recursive: true });
  await mkdir(gdsDir, { recursive: true });
  const gds = Buffer.alloc(160);
  gds.writeUInt32BE(0x00060002, 0);
  await writeFile(path.join(gdsDir, 'research_hierarchical_latch.gds'), gds);
  const manifest = { schema_version: 1, mode: 'routed', technology: 'sky130', topcell: identity.cellName, gdsSha256: sha(gds), provenance: { nativeGeneration: false, producerSchema: 'acg.retained-layout.v1' } };
  await writeFile(path.join(route, 'research_hierarchical_latch.lvs1_manifest.json'), JSON.stringify(manifest));
  const verification = {
    schemaVersion: 'acg.retained-layout-verification.v1', master: identity.cellName, subckt: identity.cellName, hard_gate_pass: true, nativeGeneration: false,
    audits: { gdsHeaderValid: true, netlistDeclaresSubckt: true, pvPass: true, lefEvidenceSubcktMatches: options.audit !== false, extractionScopeParasiticRcPass: true },
    limitations: ['Declared retained layout; not native synthesis.'],
  };
  await writeFile(path.join(route, 'research_hierarchical_latch.verification.json'), JSON.stringify(verification));
  return root;
}

describe('declared retained-layout generation', () => {
  test('plans a single declared host step with bounded timeout', () => {
    const plan = buildRetainedLayoutPlan({
      identity, workspace: '/work/ws', toolConfigurationId: 'tool-host', executablePath: '/usr/bin/python3', timeoutSeconds: 6000,
      binding: { producer: { path: '/p/producer.py', sha256: 'a'.repeat(64) }, request: { path: '/p/request.json', sha256: 'b'.repeat(64) }, cell: { master: identity.cellName, subckt: identity.cellName, gds: { path: '/a', sha256: 'c'.repeat(64) }, netlist: { path: '/b', sha256: 'd'.repeat(64) }, lef: { path: '/c', sha256: 'e'.repeat(64) }, lefEvidence: { path: '/d', sha256: 'f'.repeat(64) }, pv: { path: '/e', sha256: '1'.repeat(64) }, pex: { path: '/f', sha256: '2'.repeat(64) }, extractionEvidence: { path: '/g', sha256: '3'.repeat(64) } } },
    });
    expect(plan.steps).toHaveLength(1);
    expect(plan.steps[0]!.id).toBe('generate');
    expect(plan.steps[0]!.process!.executableDisplay).toBe('/usr/bin/python3');
    expect(plan.steps[0]!.process!.argv).toEqual(['/p/producer.py', '--input', 'input/layout-request.json', '--output', 'output/generation']);
    expect(plan.steps[0]!.process!.timeoutSeconds).toBe(1800);
    expect(plan.steps[0]!.process!.expectedOutputs).toContain('output/generation/gds/research_hierarchical_latch.gds');
  });

  test('accepts a consistent declared workspace and lists the published artifacts', async () => {
    const root = await workspace();
    const parsed = await parseRetainedLayoutOutput(root, identity);
    expect(parsed.stem).toBe(identity.cellName);
    expect(parsed.verification.hard_gate_pass).toBe(true);
    expect(retainedLayoutGenerationArtifacts(identity).map((artifact) => artifact.role)).toEqual(['generation', 'generation-verification', 'gds']);
  });

  test('rejects a failed declared audit', async () => {
    const root = await workspace({ audit: false });
    await expect(parseRetainedLayoutOutput(root, identity)).rejects.toThrow(/audit failed/);
  });
});
