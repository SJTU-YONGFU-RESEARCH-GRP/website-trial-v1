import { mkdtemp, mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import os from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, test } from 'vitest';
import {
  loadDerivativeBinding,
  buildDerivativeGenerationInputs,
  buildDerivativeGenerationPlan,
  parseDerivativeGenerationOutput,
  derivativeGenerationArtifacts,
} from '../../server/modules/acgCellgen/sourceDerivativeGeneration.ts';

const REPO = path.resolve(import.meta.dirname, '../..');
const PRODUCER = path.join(REPO, 'scripts/acg_cellgen/source_derivative.py');
const LEF_WRITER = path.join(REPO, 'scripts/acg_cellgen/lef_writer.py');
const sha = (bytes: Buffer | string) => createHash('sha256').update(bytes).digest('hex');
const tempDirs: string[] = [];
afterEach(async () => { for (const dir of tempDirs.splice(0)) await rm(dir, { recursive: true, force: true }); });
async function temp(): Promise<string> { const dir = await mkdtemp(path.join(os.tmpdir(), 'acg-derivative-test-')); tempDirs.push(dir); return dir; }
async function file(dir: string, name: string, content: Buffer | string): Promise<{ path: string; sha256: string }> {
  const target = path.join(dir, name);
  await mkdir(path.dirname(target), { recursive: true });
  await writeFile(target, content);
  return { path: target, sha256: sha(content) };
}
const gdsBytes = (() => { const bytes = Buffer.alloc(128); bytes.writeUInt32BE(0x00060002, 0); return bytes; })();

type Fixture = {
  root: string;
  requestPath: string;
  request: Record<string, unknown>;
  binding: Record<string, unknown>;
  parentGds: { path: string; sha256: string };
  parentNetlist: { path: string; sha256: string };
  parentLef: { path: string; sha256: string };
  layerMap: { path: string; sha256: string };
  lefWriter: { path: string; sha256: string };
  tiehiNetlist: { path: string; sha256: string };
  tieloNetlist: { path: string; sha256: string };
  producer: { path: string; sha256: string };
};

async function fixture(overrides: { request?: (request: Record<string, any>) => void; files?: Record<string, { path: string; sha256: string }>; producerPath?: string } = {}): Promise<Fixture> {
  const root = await temp();
  const parentGds = await file(root, 'parent/candidate.gds', gdsBytes);
  const parentNetlist = await file(root, 'parent/cell.sp', '.subckt sky130_inverter A VSS VDD Y\n*.PININFO A:I VSS:B VDD:B Y:O\nX0 Y A VSS VSS sky130_fd_pr__nfet_01v8 w=0.52u l=0.15u\n.ends sky130_inverter\n');
  const parentLef = await file(root, 'parent/inv-with-cuts.lef', 'VERSION 5.8 ;\nMACRO sky130_inverter\nEND sky130_inverter\nEND LIBRARY\n');
  const layerMap = await file(root, 'derivative/layer-map.json', JSON.stringify({ schemaVersion: 'acg.lef.layer-map.v2', connectivity: [{ lower: 'met1', upper: 'met2', cut: [68, 44] }] }));
  const lefWriter = { path: LEF_WRITER, sha256: sha(await readFile(LEF_WRITER)) };
  const tiehiNetlist = await file(root, 'cell.sp', '.subckt research_tiehi_inv_v1 HI VDD VSS\n*.PININFO HI:O VDD:B VSS:B\nX0 HI VSS VDD VDD sky130_fd_pr__pfet_01v8_hvt w=1u l=0.15u\n.ends research_tiehi_inv_v1\n');
  const tieloNetlist = await file(root, 'derivative/tielo.sp', '.subckt research_tielo_inv_v1 LO VDD VSS\n*.PININFO LO:O VDD:B VSS:B\nX0 LO VDD VSS VSS sky130_fd_pr__nfet_01v8 w=0.65u l=0.15u\n.ends research_tielo_inv_v1\n');
  const producer = { path: overrides.producerPath ?? PRODUCER, sha256: sha(await readFile(PRODUCER)) };
  const request: Record<string, any> = {
    schemaVersion: 'acg.source-derivative.v1', mode: 'parent-gate-bridge',
    parent: {
      gds: { path: '/work/input/parent/candidate.gds', sha256: parentGds.sha256 },
      source: { path: '/work/input/parent/cell.sp', sha256: parentNetlist.sha256 },
      lef: { path: '/work/input/parent/inv-with-cuts.lef', sha256: parentLef.sha256 },
    },
    layerMapSource: { path: '/work/input/derivative/layer-map.json', sha256: layerMap.sha256 },
    derivedLayerMap: { schemaVersion: 'acg.lef.layer-map.v3', name: 'source-bound-tie-cut-aware', scope: 'derived research ties' },
    frame: { dbuUm: 0.00025, nominalSizeNm: [9390, 2700], siteWidthNm: 30, siteHeightNm: 2700, rowCount: 1 },
    bridgeLayer: [68, 20],
    lefWriter: { path: '/work/input/derivative/lef_writer.py', sha256: lefWriter.sha256 },
    cells: [
      { name: 'research_tiehi_inv_v1', output: 'HI', function: '1', gateSupply: 'VSS', netlist: { path: '/work/input/cell.sp', sha256: tiehiNetlist.sha256 }, bridgeBoxNm: [425, 660, 605, 810] },
      { name: 'research_tielo_inv_v1', output: 'LO', function: '0', gateSupply: 'VDD', netlist: { path: '/work/input/derivative/tielo.sp', sha256: tieloNetlist.sha256 }, bridgeBoxNm: [425, 1590, 605, 2040] },
    ],
  };
  overrides.request?.(request);
  const requestFile = await file(root, 'request.json', JSON.stringify(request));
  const files: Record<string, { path: string; sha256: string }> = {
    'parent/candidate.gds': parentGds,
    'parent/cell.sp': parentNetlist,
    'parent/inv-with-cuts.lef': parentLef,
    'derivative/layer-map.json': layerMap,
    'derivative/lef_writer.py': lefWriter,
    'cell.sp': tiehiNetlist,
    'derivative/tielo.sp': tieloNetlist,
    ...overrides.files,
  };
  const binding = { producer, request: requestFile, files };
  return { root, requestPath: requestFile.path, request, binding, parentGds, parentNetlist, parentLef, layerMap, lefWriter, tiehiNetlist, tieloNetlist, producer };
}

function identityFor(cell: string, hashes: { producer: string; request: string; netlist: string }) {
  return {
    profile: 'sky130-legacy' as const,
    cellName: cell,
    variables: { cell_height_tracks: 9 as const, pin_access_count: 1 as const, pin_offset_phase: 0 as const, tx_arrangement: 'fold' as const, vth0Scale: 1 },
    controls: { cell_height_tracks: 'unavailable' as const, pin_access_count: 'unavailable' as const, pin_offset_phase: 'unavailable' as const, tx_arrangement: 'unavailable' as const, vth0Scale: 'unavailable' as const },
    imageDigest: 'e0042a63b5774006dc176e3ab8f895d8239087e726d04bbf2ba35d6a590b75ac',
    nativeProfileSha256: 'f'.repeat(64),
    sourceHashes: { derivativeProducer: hashes.producer, derivativeRequest: hashes.request, netlist: hashes.netlist, parentGds: 'c'.repeat(64) },
  };
}

describe('source-derivative generation source', () => {
  test('loads a fully bound derivative request and materialises frozen inputs', async () => {
    const input = await fixture();
    const { binding, parsed } = await loadDerivativeBinding(input.binding);
    expect(parsed.cells.map(cell => cell.name)).toEqual(['research_tiehi_inv_v1', 'research_tielo_inv_v1']);
    expect(parsed.parent.gds.sha256).toBe(input.parentGds.sha256);
    expect(parsed.inputs.length).toBe(7);
    const inputs = await buildDerivativeGenerationInputs(binding);
    const names = inputs.map(entry => entry.relativePath);
    expect(names).toContain('derivative/request.json');
    expect(names).toContain('derivative/source_derivative.py');
    expect(names).toContain('parent/candidate.gds');
    for (const entry of inputs) expect(sha(entry.content)).toBe(entry.sha256);
  });

  test('builds the single frozen derivative step with container mounts and honest labels', async () => {
    const input = await fixture();
    const { binding, parsed } = await loadDerivativeBinding(input.binding);
    const identity = identityFor('research_tiehi_inv_v1', { producer: input.producer.sha256, request: binding.request.sha256, netlist: input.tiehiNetlist.sha256 });
    const plan = buildDerivativeGenerationPlan({
      identity, binding, parsed, workspace: '/tmp/ws', containerStorage: { graphRoot: '/g', runRoot: '/r', xdgRuntimeDir: '/x' },
      imageId: '4'.repeat(64), toolConfigurationId: 't', timeoutSeconds: 600,
    });
    expect(plan.steps).toHaveLength(1);
    const step = plan.steps[0]!;
    expect(step.id).toBe('generate');
    expect(step.process!.argv).toContain('/tmp/ws:/work:rw');
    expect(step.process!.argv).toContain('-r');
    expect(step.process!.argv).toContain('/work/input/derivative/source_derivative.py');
    expect(step.process!.argv).toContain('ACG_DERIVATIVE_INPUT=/work/input/derivative/request.json');
    expect(step.process!.argv).toContain('sha256:' + '4'.repeat(64));
    expect(step.process!.expectedOutputs).toContain('output/derived/research_tiehi_inv_v1/generation-evidence.json');
    expect(plan.warnings.join(' ')).toMatch(/declared derivative/);
    expect(derivativeGenerationArtifacts(identity as any).map(role => role.role)).toEqual(['generation', 'generation-verification', 'gds']);
    expect(() => buildDerivativeGenerationPlan({
      identity: identityFor('unknown_cell', { producer: input.producer.sha256, request: binding.request.sha256, netlist: input.tiehiNetlist.sha256 }),
      binding, parsed, workspace: '/tmp/ws', containerStorage: { graphRoot: '/g', runRoot: '/r', xdgRuntimeDir: '/x' },
      imageId: '4'.repeat(64), toolConfigurationId: 't', timeoutSeconds: 600,
    })).toThrow(/lacks the workflow cell/);  });

  test('fails closed on unbound or inconsistent derivative bindings', async () => {
    await expect(loadDerivativeBinding({ producer: { path: PRODUCER, sha256: '0'.repeat(64) }, request: { path: '/tmp/none', sha256: '0'.repeat(64) }, files: {} })).rejects.toThrow();
    const tampered = await fixture({ request: request => { request.cells[0].netlist.sha256 = '0'.repeat(64); } });
    await expect(loadDerivativeBinding(tampered.binding)).rejects.toThrow(/not bound identically/);
    const hostPath = await fixture({ request: request => { request.parent.gds.path = '/home/duhaochen/parent.gds'; } });
    await expect(loadDerivativeBinding(hostPath.binding)).rejects.toThrow(/request reference/);
    const wrongProducer = await fixture({ producerPath: path.join(REPO, 'scripts/acg_cellgen/static_char.py') });
    await expect(loadDerivativeBinding(wrongProducer.binding)).rejects.toThrow(/installed producer/);
    const wrongMode = await fixture({ request: request => { request.mode = 'native-mr'; } });
    await expect(loadDerivativeBinding(wrongMode.binding)).rejects.toThrow(/Invalid derivative request/);
    const wrongFrame = await fixture({ request: request => { request.frame.siteHeightNm = 2100; } });
    await expect(loadDerivativeBinding(wrongFrame.binding)).rejects.toThrow(/Invalid derivative frame/);
    const oneCell = await fixture({ request: request => { request.cells = [request.cells[0]]; } });
    await expect(loadDerivativeBinding(oneCell.binding)).rejects.toThrow(/Invalid derivative cells/);
  });

  test('parses and cross-checks a verified derivative generation output', async () => {
    const root = await temp();
    const workspace = path.join(root, 'ws');
    const inputs = await fixture();
    const producerSha = inputs.producer.sha256;
    const requestSha = sha(await readFile(inputs.requestPath));
    const build = async (master: string, output: string, gateSupply: string) => {
      const cellDir = path.join(workspace, 'output/derived', master);
      await mkdir(cellDir, { recursive: true });
      const gds = Buffer.alloc(160); gds.writeUInt32BE(0x00060002, 0);
      await writeFile(path.join(cellDir, 'candidate.gds'), gds);
      await writeFile(path.join(cellDir, 'candidate.lef'), 'MACRO ' + master + '\n  PIN ' + output + '\n  PIN ' + gateSupply + '\nEND ' + master + '\n');
      const evidence = {
        schemaVersion: 'acg.source-derivative-generation.v1', master, function: output === 'HI' ? '1' : '0',
        gds: { path: path.join(cellDir, 'candidate.gds'), sha256: sha(gds) }, gdsRecordSha256: 'a'.repeat(64),
        lef: { path: path.join(cellDir, 'candidate.lef'), sha256: sha(await readFile(path.join(cellDir, 'candidate.lef'))) },
        lefEvidence: { path: path.join(cellDir, 'lef-evidence.json'), sha256: 'b'.repeat(64) },
        producer: { path: '/work/input/derivative/source_derivative.py', sha256: producerSha },
        request: { path: '/work/input/derivative/request.json', sha256: requestSha },
        parent: { gdsSha256: 'c'.repeat(64), sourceSha256: 'd'.repeat(64), lefSha256: 'e'.repeat(64) },
        derivedLayerMap: { path: '/work/output/derived/derived-layer-map.json', sha256: 'f'.repeat(64) },
        audits: { exactParentPlusBridge: true, intendedAAndSupplyM1Joined: true, outputAndOppositeSupplyDisjoint: true, serializedRecordParity: true },
        nativeGeneration: false, nativePvRun: false, nativeSimulationRun: false,
      };
      await writeFile(path.join(cellDir, 'generation-evidence.json'), JSON.stringify(evidence, null, 2));
      const manifest = { schema_version: 1, mode: 'routed', technology: 'sky130', topcell: master, terminals: [{ expected_net: output }, { expected_net: 'VDD' }, { expected_net: 'VSS' }], provenance: { producer: 'explicit source-bound physical derivative', producerSchema: 'acg.source-derivative.v1', nativeGeneration: false, parentGdsSha256: 'c'.repeat(64), bridgeNm: [425, 660, 605, 810] } };
      await writeFile(path.join(cellDir, 'manifest.json'), JSON.stringify(manifest, null, 2));
      const verification = { schemaVersion: 'acg.source-derivative-verification.v1', hard_gate_pass: true, mode: 'source-derivative', master, gdsRecordSha256: 'a'.repeat(64), producer: { sha256: producerSha }, request: { sha256: requestSha }, audits: evidence.audits, nativeGeneration: false, nativePvRun: false, nativeSimulationRun: false, scope: 'derivative only' };
      await writeFile(path.join(cellDir, 'generation-verification.json'), JSON.stringify(verification, null, 2));
      return { gds, evidence };
    };
    const hi = await build('research_tiehi_inv_v1', 'HI', 'VSS');
    await build('research_tielo_inv_v1', 'LO', 'VDD');
    const result = {
      schemaVersion: 'acg.source-derivative-result.v1', status: 'GEOMETRY_PASS', nativeGeneration: false,
      nativePvRun: false, nativeSimulationRun: false,
      cells: [
        { name: 'research_tiehi_inv_v1', output: 'HI', function: '1', gds: { path: 'x', sha256: hi.gds.toString('hex').slice(0, 0) + sha(hi.gds) }, gdsRecordSha256: 'a'.repeat(64) },
        { name: 'research_tielo_inv_v1', output: 'LO', function: '0', gds: { path: 'y', sha256: 'b'.repeat(64) }, gdsRecordSha256: 'b'.repeat(64) },
      ],
    };
    await mkdir(path.join(workspace, 'output/derived'), { recursive: true });
    await writeFile(path.join(workspace, 'output/derived/geometry-result.json'), JSON.stringify(result));
    const identity = identityFor('research_tiehi_inv_v1', { producer: producerSha, request: requestSha, netlist: inputs.tiehiNetlist.sha256 });
    const parsedOutput = await parseDerivativeGenerationOutput(workspace, identity as any);
    expect(parsedOutput.cell.name).toBe('research_tiehi_inv_v1');
    expect(parsedOutput.gdsSha256).toBe(sha(hi.gds));
    expect(parsedOutput.evidenceSha256).toBe(sha(await readFile(path.join(workspace, 'output/derived/research_tiehi_inv_v1/generation-evidence.json'))));

    const wrongProducer = identityFor('research_tiehi_inv_v1', { producer: '1'.repeat(64), request: requestSha, netlist: inputs.tiehiNetlist.sha256 });
    await expect(parseDerivativeGenerationOutput(workspace, wrongProducer as any)).rejects.toThrow(/not bound to the frozen identity/);
    const wrongGds = identityFor('research_tiehi_inv_v1', { producer: producerSha, request: requestSha, netlist: inputs.tiehiNetlist.sha256 });
    const gdsPath = path.join(workspace, 'output/derived/research_tiehi_inv_v1/candidate.gds');
    const changed = Buffer.from(await readFile(gdsPath)); changed[8] = 1;
    await writeFile(gdsPath, changed);
    await expect(parseDerivativeGenerationOutput(workspace, wrongGds as any)).rejects.toThrow(/generation evidence differs|not bound/);
  });
});
