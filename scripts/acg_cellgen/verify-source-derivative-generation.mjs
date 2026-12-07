#!/usr/bin/env node
// Real execution of the platform source-derivative generation plan.
//
// Builds a real DerivativeBinding from the retained qualified parent inventory and the research tie
// sources, materialises the frozen job inputs, executes the platform-built podman/klayout argv from
// buildDerivativeGenerationPlan, then parses the output with parseDerivativeGenerationOutput and
// checks that the derived tie LEF and GDS record digests equal the retained qualified artifacts.
//
// Scope: generation source only. No MR synthesis, PV, PEX, SPICE or qualification is claimed.
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import {
  loadDerivativeBinding,
  buildDerivativeGenerationInputs,
  buildDerivativeGenerationPlan,
  parseDerivativeGenerationOutput,
  derivativeGenerationArtifacts,
} from '../../server/modules/acgCellgen/sourceDerivativeGeneration.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const PARENT = '/home/duhaochen/dtco-m2-inputs/hierarchical-latch-assembly-v1/seam-safe-row-plan-v1';
const TIE = '/home/duhaochen/AI-Core-Workshop/evidence/acg-research-tie-readiness-v1';
const EVIDENCE = path.join(REPO, 'evidence/acg-m02-derivative-generation-v1');
const IMAGE = '44122268c1424977b827c42f4dc512a13e0e1b8c94cd216b8b16d52bf50ac91b';
const CONTAINER_STORAGE = {
  graphRoot: '/home/duhaochen/.local/share/containers/storage',
  runRoot: '/tmp/codex-podman-runtime/containers',
  xdgRuntimeDir: '/tmp/codex-podman-runtime',
};
const RETAINED = {
  research_tiehi_inv_v1: {
    lef: 'bbd87b87eb10ed7ff378df61653ab93b1020e81cfbe2a52b76a2c6c7903d0d79',
    record: 'e6b9550ccb6d41ebe89ce71b0ef26189e2ec00ecc86377f0571630d0b8c37934',
  },
  research_tielo_inv_v1: {
    lef: 'c0abe880629924eec74120e55d39b005f2148e5810ffdec3cbe87c6f0056caf6',
    record: '1f89c4d7c41261e45cc85035c8b76621dd56842a9be61cc5b0cf25d7c336d32f',
  },
};

const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });

async function main() {
  await fs.mkdir(EVIDENCE, { recursive: true });
  const requestFile = path.join(EVIDENCE, 'request.json');
  const parentGds = await ref(path.join(PARENT, 'preflight/inv/candidate.gds'));
  const parentNetlist = await ref(path.join(PARENT, 'preflight/inv/cell.sp'));
  const parentLef = await ref(path.join(PARENT, 'cut-visibility-v1/inv-with-cuts.lef'));
  const layerMap = await ref(path.join(PARENT, 'preflight/inv/layer-map.json'));
  const lefWriter = await ref(path.join(REPO, 'scripts/acg_cellgen/lef_writer.py'));
  const producer = await ref(path.join(REPO, 'scripts/acg_cellgen/source_derivative.py'));
  const tiehi = await ref(path.join(TIE, 'research_tiehi_inv_v1.sp'));
  const tielo = await ref(path.join(TIE, 'research_tielo_inv_v1.sp'));

  const request = {
    schemaVersion: 'acg.source-derivative.v1',
    mode: 'parent-gate-bridge',
    parent: {
      gds: { path: '/work/input/parent/candidate.gds', sha256: parentGds.sha256 },
      source: { path: '/work/input/parent/cell.sp', sha256: parentNetlist.sha256 },
      lef: { path: '/work/input/parent/inv-with-cuts.lef', sha256: parentLef.sha256 },
    },
    layerMapSource: { path: '/work/input/derivative/layer-map.json', sha256: layerMap.sha256 },
    derivedLayerMap: {
      schemaVersion: 'acg.lef.layer-map.v3',
      name: 'source-bound-tie-cut-aware',
      scope: 'Derived research ties: exact connected conductor and cut ownership, no native legal-placement qualification',
    },
    frame: { dbuUm: 0.00025, nominalSizeNm: [9390, 2700], siteWidthNm: 30, siteHeightNm: 2700, rowCount: 1 },
    bridgeLayer: [68, 20],
    lefWriter: { path: '/work/input/derivative/lef_writer.py', sha256: lefWriter.sha256 },
    cells: [
      { name: 'research_tiehi_inv_v1', output: 'HI', function: '1', gateSupply: 'VSS', netlist: { path: '/work/input/cell.sp', sha256: tiehi.sha256 }, bridgeBoxNm: [425, 660, 605, 810] },
      { name: 'research_tielo_inv_v1', output: 'LO', function: '0', gateSupply: 'VDD', netlist: { path: '/work/input/derivative/tielo.sp', sha256: tielo.sha256 }, bridgeBoxNm: [425, 1590, 605, 2040] },
    ],
  };
  await fs.writeFile(requestFile, JSON.stringify(request, null, 2) + '\n');
  const bindingValue = {
    producer,
    request: await ref(requestFile),
    files: {
      'parent/candidate.gds': parentGds,
      'parent/cell.sp': parentNetlist,
      'parent/inv-with-cuts.lef': parentLef,
      'derivative/layer-map.json': layerMap,
      'derivative/lef_writer.py': lefWriter,
      'cell.sp': tiehi,
      'derivative/tielo.sp': tielo,
    },
  };
  await fs.writeFile(path.join(EVIDENCE, 'binding.json'), JSON.stringify(bindingValue, null, 2) + '\n');

  const { binding, parsed } = await loadDerivativeBinding(bindingValue);
  const workRoot = await fs.mkdtemp('/tmp/acg-derivative-generation-');
  const workspace = path.join(workRoot, 'workspace');
  await fs.mkdir(path.join(workspace, 'input'), { recursive: true });
  const inputs = await buildDerivativeGenerationInputs(binding);
  for (const input of inputs) {
    const target = path.join(workspace, 'input', input.relativePath);
    await fs.mkdir(path.dirname(target), { recursive: true });
    await fs.writeFile(target, input.content);
    if ((await sha(target)) !== input.sha256) throw new Error('Materialised derivative input differs: ' + input.relativePath);
  }

  const cases = [];
  for (const cell of parsed.cells) {
    const identity = {
      profile: 'sky130-legacy',
      cellName: cell.name,
      variables: { cell_height_tracks: 9, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold', vth0Scale: 1 },
      controls: { cell_height_tracks: 'unavailable', pin_access_count: 'unavailable', pin_offset_phase: 'unavailable', tx_arrangement: 'unavailable', vth0Scale: 'unavailable' },
      imageDigest: 'e0042a63b5774006dc176e3ab8f895d8239087e726d04bbf2ba35d6a590b75ac',
      nativeProfileSha256: 'f'.repeat(64),
      sourceHashes: {
        derivativeProducer: producer.sha256,
        derivativeRequest: binding.request.sha256,
        netlist: cell.netlist.sha256,
        parentGds: parentGds.sha256,
        parentNetlist: parentNetlist.sha256,
        parentLef: parentLef.sha256,
        layerMap: layerMap.sha256,
        lefWriter: lefWriter.sha256,
      },
    };
    const plan = buildDerivativeGenerationPlan({
      identity,
      binding,
      parsed,
      workspace,
      containerStorage: CONTAINER_STORAGE,
      imageId: IMAGE,
      toolConfigurationId: 'derive',
      timeoutSeconds: 600,
    });
    await fs.mkdir(path.join(workspace, 'output'), { recursive: true });
    await fs.rm(path.join(workspace, 'output/derived'), { recursive: true, force: true });
    const step = plan.steps[0];
    const started = Date.now();
    const run = spawnSync(step.process.executableDisplay, step.process.argv, {
      cwd: workspace,
      timeout: step.process.timeoutSeconds * 1000,
      encoding: 'utf8',
      env: { ...process.env },
    });
    const elapsed = (Date.now() - started) / 1000;
    await fs.writeFile(path.join(workspace, 'output/derived.producer.log'), (run.stdout ?? '') + (run.stderr ?? ''));
    if (run.status !== 0) throw new Error('Derivative generation failed for ' + cell.name + ': ' + (run.stderr ?? run.stdout ?? '').slice(-800));
    const output = await parseDerivativeGenerationOutput(workspace, identity);
    const result = JSON.parse(await fs.readFile(path.join(workspace, 'output/derived/geometry-result.json'), 'utf8'));
    const record = result.cells.find((entry) => entry.name === cell.name).gdsRecordSha256;
    const retained = RETAINED[cell.name];
    cases.push({
      cell: cell.name,
      identityCellName: identity.cellName,
      exitCode: run.status,
      elapsedSeconds: elapsed,
      planStep: { id: step.id, executable: step.process.executableDisplay, argv: step.process.argv, timeoutSeconds: step.process.timeoutSeconds },
      expectedOutputs: step.process.expectedOutputs,
      gdsSha256: output.gdsSha256,
      evidenceSha256: output.evidenceSha256,
      lefSha256: await sha(output.lefPath),
      gdsRecordSha256: record,
      retainedLefMatches: (await sha(output.lefPath)) === retained.lef,
      retainedRecordMatches: record === retained.record,
      artifacts: derivativeGenerationArtifacts(identity),
      nativeGeneration: false,
    });
    const artifactRoot = path.join(EVIDENCE, 'output', cell.name);
    await fs.mkdir(artifactRoot, { recursive: true });
    for (const name of ['candidate.gds', 'candidate.lef', 'generation-evidence.json', 'manifest.json']) {
      await fs.copyFile(path.join(workspace, 'output/derived', cell.name, name), path.join(artifactRoot, name));
    }
  }
  await fs.copyFile(path.join(workspace, 'output/derived/geometry-result.json'), path.join(EVIDENCE, 'output/geometry-result.json'));
  await fs.copyFile(path.join(workspace, 'output/derived.producer.log'), path.join(EVIDENCE, 'producer.log'));
  const receipt = {
    schemaVersion: 'acg.m02-derivative-generation-evidence.v1',
    scope: 'Platform-built generation plan executed once in the pinned research image; geometry only. No MR synthesis, PV, PEX, SPICE, Ibex, qualification or PPA is claimed.',
    image: IMAGE,
    containerStorage: CONTAINER_STORAGE,
    request: await ref(requestFile),
    binding: await ref(path.join(EVIDENCE, 'binding.json')),
    producer,
    plan: { builder: 'buildDerivativeGenerationPlan', capabilityVersion: 'acg.cellgen.native.v1' },
    cases,
    nativeGeneration: false,
    nativePvRun: false,
    nativeSimulationRun: false,
    createdAt: new Date().toISOString(),
  };
  await fs.writeFile(path.join(EVIDENCE, 'receipt.json'), JSON.stringify(receipt, null, 2) + '\n');
  await fs.rm(workRoot, { recursive: true, force: true });
  const ok = cases.every((entry) => entry.retainedLefMatches && entry.retainedRecordMatches && entry.exitCode === 0);
  console.log(JSON.stringify({ ok, cases: cases.map((entry) => ({ cell: entry.cell, lefMatch: entry.retainedLefMatches, recordMatch: entry.retainedRecordMatches, seconds: entry.elapsedSeconds })) }, null, 2));
  if (!ok) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
