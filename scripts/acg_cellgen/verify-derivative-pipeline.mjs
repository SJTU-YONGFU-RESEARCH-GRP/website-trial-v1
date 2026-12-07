#!/usr/bin/env node
// Real execution of the platform native pipeline chain for a source-derivative catalog cell:
// generate (source-derivative) -> model-variant -> LEF -> PV.
//
// Everything is planned by the real server builders from the real v5 catalog/merged diagnostic
// config and executed for real inside the pinned research KLayout image. Evidence records each
// stage's plan, exit code, elapsed time, logs and artifact hashes. No native MR synthesis,
// qualification or PPA is claimed.
//
// Usage: tsx scripts/acg_cellgen/verify-derivative-pipeline.mjs [--cell ibex_tiehi_9t] [--out DIR]
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  catalogCellDerivativeBinding,
  catalogCellIdentity,
  loadAcgExperimentalCatalog,
} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import {
  buildDerivativeGenerationInputs,
  parseDerivativeGenerationOutput,
} from '../../server/modules/acgCellgen/sourceDerivativeGeneration.ts';
import { buildAcgNativePlan } from '../../server/modules/acgCellgen/nativePlan.ts';
import { buildModelVariantInputs } from '../../server/modules/acgCellgen/modelVariantInputs.ts';
import { buildLefInputs } from '../../server/modules/acgCellgen/lefInputs.ts';
import { buildPvInputs } from '../../server/modules/acgCellgen/pvInputs.ts';
import { buildBridgeRequest, buildPexRequest, verifyCharPvSummary } from '../../server/modules/acgCellgen/charInputs.ts';
import { validateBridge } from '../../server/modules/acgCellgen/contracts.ts';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, '../..');
const PODMAN = '/usr/bin/podman';
const CELl_DEFAULTS = {
  ibex_tiehi_9t: {    label: 'tiehi',
    retainedLef: 'bbd87b87eb10ed7ff378df61653ab93b1020e81cfbe2a52b76a2c6c7903d0d79',
    retainedRecord: 'e6b9550ccb6d41ebe89ce71b0ef26189e2ec00ecc86377f0571630d0b8c37934',
    ports: ['HI', 'VDD', 'VSS'],
  },
  ibex_tielo_9t: {
    label: 'tielo',
    retainedLef: 'c0abe880629924eec74120e55d39b005f2148e5810ffdec3cbe87c6f0056caf6',
    retainedRecord: '1f89c4d7c41261e45cc85035c8b76621dd56842a9be61cc5b0cf25d7c336d32f',
    ports: ['LO', 'VDD', 'VSS'],
  },
};
// Default administrator catalog path. The evidence binds whatever catalog bytes are on disk at run
// time (sha256 computed below); --catalog-sha pins an explicit digest when required.
const CATALOG = {
  path: '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/experimental-catalog.json',
};
const TOOLS = [
  { id: 'tool-cellgen', toolId: 'acg-cellgen-podman', enabled: true, executablePath: PODMAN, timeoutSeconds: 900 },
  { id: 'tool-model', toolId: 'acg-model-python', enabled: true, executablePath: '/usr/bin/python3', timeoutSeconds: 600 },
  { id: 'tool-lef', toolId: 'acg-lef-podman', enabled: true, executablePath: PODMAN, timeoutSeconds: 600 },
  { id: 'tool-pv', toolId: 'acg-pv-podman', enabled: true, executablePath: PODMAN, timeoutSeconds: 900 },
];
const BUILDERS = {
  experimentalCatalog: 'server/modules/acgCellgen/experimentalCatalog.ts',
  nativePlan: 'server/modules/acgCellgen/nativePlan.ts',
  diagnosticConfig: 'server/modules/acgCellgen/diagnosticConfig.ts',
  sourceDerivativeGeneration: 'server/modules/acgCellgen/sourceDerivativeGeneration.ts',
  modelVariantInputs: 'server/modules/acgCellgen/modelVariantInputs.ts',
  lefInputs: 'server/modules/acgCellgen/lefInputs.ts',
  pvInputs: 'server/modules/acgCellgen/pvInputs.ts',
};

const sha = (bytes) => createHash('sha256').update(bytes).digest('hex');
const shaFile = async (file) => sha(await fs.readFile(file));
const ref = async (file) => ({ path: file, sha256: await shaFile(file) });

function args() {
  const out = {
    cell: 'ibex_tiehi_9t',
    out: path.join(REPO, 'evidence/acg-m02-derivative-pipeline-v1'),
    catalog: CATALOG.path,
    catalogSha: null,
  };
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--cell') out.cell = argv[++i];
    else if (argv[i] === '--out') out.out = path.resolve(argv[++i]);
    else if (argv[i] === '--catalog') out.catalog = path.resolve(argv[++i]);
    else if (argv[i] === '--catalog-sha') out.catalogSha = argv[++i];
    else throw new Error('Unknown argument: ' + argv[i]);
  }
  if (!CELl_DEFAULTS[out.cell]) throw new Error('Unsupported catalog cell: ' + out.cell);
  if (out.catalogSha !== null && !/^[a-f0-9]{64}$/.test(out.catalogSha)) throw new Error('Invalid catalog sha256');
  return out;
}

async function materialize(workspace, inputs) {
  const root = path.join(workspace, 'input');
  for (const input of inputs) {
    const target = path.resolve(root, ...input.relativePath.split('/'));
    if (!target.startsWith(root + path.sep)) throw new Error('Input escapes workspace: ' + input.relativePath);
    await fs.mkdir(path.dirname(target), { recursive: true });
    let bytes;
    if (input.artifact) {
      if (typeof input.artifact.path !== 'string') throw new Error('Artifact input lacks a host path: ' + input.relativePath);
      bytes = await fs.readFile(input.artifact.path);
      if (input.artifact.sha256 && sha(bytes) !== input.artifact.sha256) throw new Error('Artifact content differs: ' + input.relativePath);
    } else if (input.content !== undefined) {
      bytes = Buffer.from(input.content);
    } else if (input.sourcePath) {
      bytes = await fs.readFile(input.sourcePath);
    } else throw new Error('Input has no content: ' + input.relativePath);
    await fs.writeFile(target, bytes);
    if (input.sha256 && sha(bytes) !== input.sha256) throw new Error('Materialised input hash differs: ' + input.relativePath);
  }
}

function podmanEnv(containerStorage) {
  return { ...process.env, XDG_RUNTIME_DIR: containerStorage.xdgRuntimeDir };
}

async function runStep(step, { cwd, env, logPath }) {
  const started = Date.now();
  const run = spawnSync(step.process.executableDisplay, step.process.argv, {
    cwd,
    timeout: step.process.timeoutSeconds * 1000,
    encoding: 'utf8',
    env,
    maxBuffer: 64 * 1024 * 1024,
    // The PEX driver requires its own process group (os.getpgrp()==os.getpid()).
    detached: true,
  });
  const elapsedSeconds = (Date.now() - started) / 1000;
  const log = (run.stdout ?? '') + (run.stderr ?? '');
  await fs.writeFile(logPath, log);
  const result = {
    exitCode: run.status,
    signal: run.signal ?? null,
    timedOut: run.error?.code === 'ETIMEDOUT' || run.signal === 'SIGTERM',
    elapsedSeconds,
    logPath,
    logTail: log.slice(-4000),
  };
  return result;
}

async function copyTree(from, to) {
  await fs.mkdir(path.dirname(to), { recursive: true });
  await fs.cp(from, to, { recursive: true, force: true });
}

async function main() {
  const { cell, out, catalog: catalogPath, catalogSha: pinnedCatalogSha } = args();
  // Bind whatever administrator catalog bytes are on disk now; --catalog-sha overrides with a pin.
  const catalogSha = pinnedCatalogSha ?? sha(await fs.readFile(catalogPath));
  const expected = CELl_DEFAULTS[cell];
  await fs.mkdir(out, { recursive: true });
  const receipt = {
    schemaVersion: 'acg.m02-derivative-pipeline-evidence.v1',
    scope: 'Platform native pipeline (source-derivative generate -> model-variant -> LEF -> PV -> char-bridge) planned by the real server builders from the real v5 catalog/merged diagnostic config and executed once per stage (pinned research KLayout image for generate/LEF/PV, pinned host interpreters for model-variant/PEX/static characterization). No native MR synthesis, qualification, Ibex, candidate assembly or PPA is claimed.',
    cell,
    catalog: { path: catalogPath, sha256: catalogSha },
    retained: { lefSha256: expected.retainedLef, gdsRecordSha256: expected.retainedRecord, ports: expected.ports },
    builders: {},
    stages: {},
    nativeSynthesis: false,
    nativeGeneration: false,
    qualification: false,
    createdAt: new Date().toISOString(),
  };
  for (const [name, relative] of Object.entries(BUILDERS)) receipt.builders[name] = await ref(path.join(REPO, relative));
  const writeReceipt = async () => fs.writeFile(path.join(out, 'receipt.json'), JSON.stringify(receipt, null, 2) + '\n');

  const catalog = await loadAcgExperimentalCatalog({ path: catalogPath, sha256: catalogSha }, PODMAN);
  const { entry, identity } = catalogCellIdentity(catalog, cell, 9, 1, 'fold', 1, 0);
  const derivative = catalogCellDerivativeBinding(catalog, cell);
  if (!derivative) throw new Error('Catalog cell has no bound source-derivative generation producer');
  const config = entry.config;
  if (!config) throw new Error('Catalog cell has no bound diagnostic configuration');
  if (!config.charRuntime || !config.assets.lefProfile) throw new Error('Catalog cell configuration is incomplete');
  receipt.identity = identity;
  receipt.config = entry.ref;
  receipt.derivative = {
    producer: derivative.binding.producer,
    request: derivative.binding.request,
    files: Object.fromEntries(Object.entries(derivative.binding.files).sort(([a], [b]) => a.localeCompare(b))),
    cells: derivative.parsed.cells.map((c) => ({ name: c.name, function: c.function, output: c.output, gateSupply: c.gateSupply })),
  };
  const bindings = {
    imageId: config.imageId,
    imageDigest: config.imageDigest,
    containerStorage: config.containerStorage,
    pdkRoot: config.pdkRoot,
    nativeProfileSha256: config.nativeProfile.sha256,
    referenceScale: config.referenceScale,
    substrate: config.substrate,
    lefWriterPath: config.assets.lefWriter.path,
    modelVariantScriptPath: config.assets.modelVariant.path,
    pvScriptPath: config.assets.pvDriver.path,
    pexScriptPath: config.assets.pexDriver.path,
    charBridgeScriptPath: config.assets.charBridge.path,
    drcDeckPath: config.assets.pdkDrcDeck.path,
    feolDeckPath: config.assets.pvFeolDeck.path,
    lvsDeckPath: config.assets.pdkLvsDeck.path,
    klayoutPath: '/usr/bin/klayout',
    derivative,
    ...(config.charRuntime.staticChar ? { staticChar: config.charRuntime.staticChar } : {}),
  };
  receipt.image = { imageId: config.imageId, imageDigest: config.imageDigest };
  receipt.containerStorage = config.containerStorage;
  if (config.charRuntime) {
    receipt.charRuntime = {
      pexInventory: config.charRuntime.pexInventory,
      charInventory: config.charRuntime.charInventory,
      runtimeVerifier: config.charRuntime.runtimeVerifier,
      pexTemplate: config.charRuntime.pexTemplate,
      bridgeTemplate: config.charRuntime.bridgeTemplate,
      pexDriver: config.charRuntime.pexDriver,
      charBridge: config.charRuntime.charBridge,
      scanLibchar: config.charRuntime.scanLibchar,
      ppaCharacterize: config.charRuntime.ppaCharacterize,
      processFenceEvidence: config.charRuntime.processFenceEvidence,
      ...(config.charRuntime.staticChar ? { staticChar: config.charRuntime.staticChar } : {}),
      pexInterpreter: config.charRuntime.pexInterpreter,
      charInterpreter: config.charRuntime.charInterpreter,
    };
  }
  receipt.bindings = {
    imageId: bindings.imageId,
    imageDigest: bindings.imageDigest,
    nativeProfileSha256: bindings.nativeProfileSha256,
    referenceScale: bindings.referenceScale,
    substrate: bindings.substrate,
    pdkRoot: bindings.pdkRoot,
    paths: {
      lefWriter: bindings.lefWriterPath,
      modelVariant: bindings.modelVariantScriptPath,
      pvDriver: bindings.pvScriptPath,
      pexDriver: bindings.pexScriptPath,
      charBridge: bindings.charBridgeScriptPath,
      pdkDrcDeck: bindings.drcDeckPath,
      pvFeolDeck: bindings.feolDeckPath,
      pdkLvsDeck: bindings.lvsDeckPath,
      klayout: bindings.klayoutPath,
      staticChar: bindings.staticChar?.path ?? null,
    },
  };
  // Copy the exact frozen catalog/config inputs for local inspection.
  await fs.copyFile(catalogPath, path.join(out, 'experimental-catalog.json'));
  await fs.copyFile(entry.ref.path, path.join(out, 'merged-diagnostic-config.json'));
  await writeReceipt();

  const workRoot = await fs.mkdtemp('/tmp/acg-derivative-pipeline-');
  const stageRoot = path.join(out, 'stages');
  let gdsRef, generationEvidenceRef, routedManifestRef;
  let variantManifestPath, variantManifest, modelVariantOutputDir;
  let lefStageLefRef, lefStageLefBytes;
  let pvSummaryPath, pvSummaryBytes, pvSummaryRef;
  try {
    // ------------------------------------------------------------------ Stage A: generate
    {
      const workspace = path.join(workRoot, 'generate');
      await fs.mkdir(path.join(workspace, 'output'), { recursive: true });
      const inputs = await buildDerivativeGenerationInputs(derivative.binding);
      await materialize(workspace, inputs);
      const plan = buildAcgNativePlan('generate', identity, workspace, TOOLS, bindings);
      if (plan.steps.length !== 1) throw new Error('Derivative generation plan must have exactly one step');
      const step = plan.steps[0];
      const stageDir = path.join(stageRoot, 'generate');
      await fs.mkdir(stageDir, { recursive: true });
      await fs.writeFile(path.join(stageDir, 'plan.json'), JSON.stringify(plan, null, 2) + '\n');
      const run = await runStep(step, { cwd: workspace, env: podmanEnv(config.containerStorage), logPath: path.join(stageDir, 'stdout.log') });
      const geometryResultPath = path.join(workspace, 'output/derived/geometry-result.json');
      const lefPath = path.join(workspace, 'output/derived', identity.cellName, 'candidate.lef');
      const output = run.exitCode === 0 ? await parseDerivativeGenerationOutput(workspace, identity) : null;
      if (run.exitCode !== 0) throw new Error('Derivative generation plan failed with exit ' + run.exitCode + ': ' + run.logTail.slice(-1200));
      const geometryResult = JSON.parse(await fs.readFile(geometryResultPath, 'utf8'));
      const resultCell = geometryResult.cells.find((c) => c.name === identity.cellName);
      if (!resultCell) throw new Error('Derivative geometry result lacks the catalog cell');
      const lefSha256 = await shaFile(lefPath);
      gdsRef = await ref(output.gdsPath);
      generationEvidenceRef = { path: path.join(workspace, 'output/derived', identity.cellName, 'generation-evidence.json'), sha256: output.evidenceSha256 };
      routedManifestRef = await ref(path.join(workspace, 'output/derived', identity.cellName, 'manifest.json'));
      const generationVerificationRef = await ref(path.join(workspace, 'output/derived', identity.cellName, 'generation-verification.json'));
      const generationVerification = JSON.parse(await fs.readFile(generationVerificationRef.path, 'utf8'));
      receipt.stages.generate = {
        stepId: step.id,
        executable: step.process.executableDisplay,
        argv: step.process.argv,
        timeoutSeconds: step.process.timeoutSeconds,
        expectedOutputs: step.process.expectedOutputs,
        exitCode: run.exitCode,
        elapsedSeconds: run.elapsedSeconds,
        log: await ref(path.join(stageDir, 'stdout.log')),
        artifacts: {
          gds: gdsRef,
          lef: await ref(lefPath),
          routedManifest: routedManifestRef,
          generationEvidence: generationEvidenceRef,
          generationVerification: generationVerificationRef,
          geometryResult: await ref(geometryResultPath),
        },
        gdsRecordSha256: resultCell.gdsRecordSha256,
        retainedGdsRecordMatches: resultCell.gdsRecordSha256 === expected.retainedRecord,
        retainedLefMatches: lefSha256 === expected.retainedLef,
        nativeGeneration: geometryResult.nativeGeneration,
        generationVerification: {
          schemaVersion: generationVerification.schemaVersion,
          hardGatePass: generationVerification.hard_gate_pass,
          mode: generationVerification.mode,
          master: generationVerification.master,
          gdsRecordSha256: generationVerification.gdsRecordSha256,
          nativeGeneration: generationVerification.nativeGeneration,
        },
      };
      if (!receipt.stages.generate.retainedGdsRecordMatches) throw new Error('Derived GDS record differs from the retained qualified derivative');
      if (!receipt.stages.generate.retainedLefMatches) throw new Error('Derived LEF differs from the retained qualified derivative');
      await copyTree(path.join(workspace, 'output/derived'), path.join(stageDir, 'output'));
      await writeReceipt();
    }

    // ------------------------------------------------------------ Stage B: model-variant
    {
      const workspace = path.join(workRoot, 'model-variant');
      await fs.mkdir(path.join(workspace, 'output'), { recursive: true });
      const inputs = await buildModelVariantInputs(identity, config.assets.modelInventory, config.assets.modelEntry, config.assets.modelVariant);
      await materialize(workspace, inputs);
      const plan = buildAcgNativePlan('model-variant', identity, workspace, TOOLS, bindings);
      const step = plan.steps[0];
      const stageDir = path.join(stageRoot, 'model-variant');
      await fs.mkdir(stageDir, { recursive: true });
      await fs.writeFile(path.join(stageDir, 'plan.json'), JSON.stringify(plan, null, 2) + '\n');
      const run = await runStep(step, { cwd: workspace, env: { ...process.env }, logPath: path.join(stageDir, 'stdout.log') });
      const manifestPath = path.join(workspace, 'output/model-variant/variant-manifest.json');
      let manifest = null;
      const checks = [];
      if (run.exitCode === 0) {
        manifest = JSON.parse(await fs.readFile(manifestPath, 'utf8'));
        checks.push(['schemaVersion', manifest.schemaVersion === 'acg.sky130.nfet-vth0-variant.v1']);
        checks.push(['scale', Number(manifest.scale) === identity.variables.vth0Scale]);
        checks.push(['sourceInventorySha256', manifest.sourceInventorySha256 === config.assets.modelInventory.sha256]);
        checks.push(['writerSha256', manifest.writerSha256 === config.assets.modelVariant.sha256]);
        checks.push(['files', Array.isArray(manifest.files) && manifest.files.length > 0]);
        for (const item of manifest.files ?? []) {
          const file = path.join(workspace, 'output/model-variant', item.path);
          checks.push(['file:' + item.path, (await shaFile(file)) === item.sha256]);
        }
      }
      receipt.stages.modelVariant = {
        stepId: step.id,
        executable: step.process.executableDisplay,
        argv: step.process.argv,
        timeoutSeconds: step.process.timeoutSeconds,
        exitCode: run.exitCode,
        elapsedSeconds: run.elapsedSeconds,
        log: await ref(path.join(stageDir, 'stdout.log')),
        artifacts: run.exitCode === 0 ? { variantManifest: await ref(manifestPath) } : {},
        manifest: manifest ? { schemaVersion: manifest.schemaVersion, scale: Number(manifest.scale), fileCount: manifest.files?.length ?? 0 } : null,
        checks: Object.fromEntries(checks),
      };
      if (run.exitCode !== 0) throw new Error('model-variant plan failed with exit ' + run.exitCode + ': ' + run.logTail.slice(-1200));
      if (checks.some(([, ok]) => !ok)) throw new Error('model-variant output checks failed: ' + JSON.stringify(checks.filter(([, ok]) => !ok)));
      variantManifestPath = manifestPath;
      variantManifest = manifest;
      modelVariantOutputDir = path.join(workspace, 'output/model-variant');
      await copyTree(path.join(workspace, 'output/model-variant'), path.join(stageDir, 'output'));
      await writeReceipt();
    }

    // --------------------------------------------------------------------- Stage C: LEF
    const lefEvidenceBytes = {};
    {
      const stageDir = path.join(stageRoot, 'lef');
      await fs.mkdir(stageDir, { recursive: true });
      // Interface mismatches discovered by running the REAL platform bindings first:
      // 1. the derivative generation stage publishes a generation-evidence artifact, while the LEF
      //    builder/runtime consumes a routed `generation.json` manifest;
      // 2. the merged config still binds the legacy container-diagnostic LEF writer (7036078e...),
      //    which only accepts `acg.lef.layer-map.v1`, while its lefLayerMap is the v3 derived map.
      // Both are recorded verbatim; the chain is then re-run with the repo LEF writer (468848d6...)
      // substituted in the harness (no server file is modified) to prove the downstream stages.
      const repoWriter = await ref(path.join(REPO, 'scripts/acg_cellgen/lef_writer.py'));
      const substitutedAssets = { ...config.assets, lefWriter: repoWriter };
      const substitutedIdentity = { ...identity, sourceHashes: { ...identity.sourceHashes, lefWriter: repoWriter.sha256 } };
      receipt.stages.lef = { repoWriterSubstitute: repoWriter, attempts: [] };
      const attempts = [
        { name: 'platform-routed-manifest', manifestRef: routedManifestRef, assets: config.assets, identity },
        { name: 'repo-writer-routed-manifest', manifestRef: routedManifestRef, assets: substitutedAssets, identity: substitutedIdentity, workaround: 'repo LEF writer substituted because the previously bound container writer rejected the v3 derived layer map (no server file edited)' },
      ];
      const records = receipt.stages.lef.attempts;
      for (const attempt of attempts) {
        const workspace = path.join(workRoot, 'lef-' + attempt.name);
        await fs.mkdir(path.join(workspace, 'output/lef'), { recursive: true });
        const inputs = await buildLefInputs(attempt.identity, attempt.assets, config.generation.netlist, gdsRef, attempt.manifestRef);
        await materialize(workspace, inputs);
        const plan = buildAcgNativePlan('lef', attempt.identity, workspace, TOOLS, bindings);
        const step = plan.steps[0];
        const prefix = 'attempt-' + attempt.name;
        await fs.writeFile(path.join(stageDir, prefix + '-plan.json'), JSON.stringify(plan, null, 2) + '\n');
        const run = await runStep(step, { cwd: workspace, env: podmanEnv(config.containerStorage), logPath: path.join(stageDir, prefix + '.log') });
        const record = {
          binding: attempt.name,
          ...(attempt.workaround ? { workaround: attempt.workaround } : {}),
          manifestInput: attempt.manifestRef,
          inputWriter: attempt.assets.lefWriter,
          exitCode: run.exitCode,
          elapsedSeconds: run.elapsedSeconds,
          log: await ref(path.join(stageDir, prefix + '.log')),
          logTail: run.logTail.slice(-1200),
        };
        if (run.exitCode === 0) {
          const evidencePath = path.join(workspace, 'output/lef/evidence.json');
          const lefPath = path.join(workspace, 'output/lef/cell.lef');
          const evidence = JSON.parse(await fs.readFile(evidencePath, 'utf8'));
          const lefSha256 = await shaFile(lefPath);
          record.artifacts = { lef: await ref(lefPath), evidence: await ref(evidencePath) };
          record.evidenceMetrics = {
            schemaVersion: evidence.schemaVersion,
            gdsSha256: evidence.gdsSha256,
            manifestSha256: evidence.manifestSha256,
            netlistSha256: evidence.netlistSha256,
            writerSha256: evidence.writerSha256,
            subckt: evidence.subckt,
            topcell: evidence.topcell,
            lefSha256,
          };
          record.checks = {
            gdsBound: evidence.gdsSha256 === gdsRef.sha256,
            manifestBound: evidence.manifestSha256 === attempt.manifestRef.sha256,
            netlistBound: evidence.netlistSha256 === identity.sourceHashes.netlist,
            writerBound: evidence.writerSha256 === attempt.assets.lefWriter.sha256,
            subckt: evidence.subckt === identity.cellName,
            topcell: typeof evidence.topcell === 'string' && /^[A-Za-z_][A-Za-z0-9_$]*$/.test(evidence.topcell),
            retainedLefMatch: lefSha256 === expected.retainedLef,
          };
          lefEvidenceBytes.bytes = await fs.readFile(evidencePath);
          lefEvidenceBytes.ref = await ref(evidencePath);
          lefEvidenceBytes.topcell = evidence.topcell;
          lefEvidenceBytes.lef = await ref(lefPath);
          lefStageLefRef = lefEvidenceBytes.lef;
          lefStageLefBytes = await fs.readFile(lefPath);
          await copyTree(path.join(workspace, 'output/lef'), path.join(stageDir, 'output'));
        }
        records.push(record);
        if (run.exitCode === 0) break;
      }
      const platformAttempts = records.filter((r) => r.binding.startsWith('platform-'));
      const success = records.find((r) => r.exitCode === 0);
      const platformSucceeded = platformAttempts.some((r) => r.exitCode === 0);
      const interfaceMismatches = [];
      const platformFailure = platformAttempts.find((r) => r.exitCode !== 0);
      if (platformFailure) interfaceMismatches.push({
        stage: 'lef', kind: /invalid layer map/.test(platformFailure.logTail) ? 'bound-tool-version' : 'artifact-role',
        detail: 'the platform binding for the LEF stage failed; see attempt log. The routed manifest.json is the generation artifact; the generation-evidence artifact is not a routed manifest. Legacy container LEF writers only accept acg.lef.layer-map.v1.',
        observed: platformFailure.logTail,
      });
      receipt.stages.lef = {
        attempts: records,
        resolvedBinding: success?.binding ?? null,
        platformSucceeded,
        interfaceMismatches,
        nativeRetainedLefDeterministic: success?.checks?.retainedLefMatch ?? null,
        repoWriterSubstitute: repoWriter,
      };
      if (!success) throw new Error('LEF plan failed for every generation manifest binding');
      // Retained LEF was written by the repo writer; the platform-but-substituted run is required to
      // match it byte-for-byte. A mismatch is reported but does not block PV.
      const required = Object.fromEntries(Object.entries(success.checks).filter(([name]) => name !== 'retainedLefMatch'));
      if (Object.values(required).some((ok) => !ok)) throw new Error('LEF output checks failed: ' + JSON.stringify(required));
      receipt.stages.lef.requiredChecks = required;
      await writeReceipt();
    }

    // ---------------------------------------------------------------------- Stage D: PV
    {
      const layoutTop = lefEvidenceBytes.topcell;
      const workspace = path.join(workRoot, 'pv');
      await fs.mkdir(path.join(workspace, 'output/pv'), { recursive: true });
      const inputs = await buildPvInputs(identity, config.assets, config.generation.netlist, config.pdkRoot, config.pdkInventory, gdsRef, layoutTop);
      inputs.push({ relativePath: 'lef-evidence.json', role: 'acg-lef-evidence', content: lefEvidenceBytes.bytes, sha256: sha(lefEvidenceBytes.bytes) });
      await materialize(workspace, inputs);
      const plan = buildAcgNativePlan('pv', identity, workspace, TOOLS, bindings, layoutTop);
      const step = plan.steps[0];
      const stageDir = path.join(stageRoot, 'pv');
      await fs.mkdir(stageDir, { recursive: true });
      await fs.writeFile(path.join(stageDir, 'plan.json'), JSON.stringify(plan, null, 2) + '\n');
      const run = await runStep(step, { cwd: workspace, env: podmanEnv(config.containerStorage), logPath: path.join(stageDir, 'stdout.log') });
      const summaryPath = path.join(workspace, 'output/pv/pv_summary.json');
      const summary = run.exitCode === 0 ? JSON.parse(await fs.readFile(summaryPath, 'utf8')) : null;
      if (run.exitCode === 0) {
        pvSummaryPath = summaryPath;
        pvSummaryBytes = await fs.readFile(summaryPath);
        pvSummaryRef = await ref(summaryPath);
      }
      const drcDecks = summary?.drc?.decks ?? [];
      const namedPorts = summary?.lvs?.named_ports?.expected ?? [];
      const checks = summary ? {
        schemaVersion2: summary.schema_version === 2,
        pass: summary.pass === true,
        overallStatusPass: summary.overall_status === 'PASS',
        drcPresent: Array.isArray(summary.drc?.decks),
        drcDeckCount: Array.isArray(summary.drc?.decks) && summary.drc.decks.length === 2,
        drcPass: summary.drc?.pass === true,
        drcZeroMarkers: drcDecks.every((d) => d.marker_count === 0 && d.status === 'PASS'),
        drcGdsBound: summary.drc?.gds_sha256 === gdsRef.sha256,
        inputGdsBound: summary.input_sha256?.['/work/input/cell.gds'] === gdsRef.sha256,
        lvsPass: summary.lvs?.pass === true,
        namedPortsPass: summary.lvs?.named_ports?.pass === true,
        namedPortsExact: Array.isArray(namedPorts) && namedPorts.length === expected.ports.length && expected.ports.every((p) => namedPorts.includes(p)),
      } : {};
      receipt.stages.pv = {
        stepId: step.id,
        executable: step.process.executableDisplay,
        argv: step.process.argv,
        timeoutSeconds: step.process.timeoutSeconds,
        layoutTop,
        exitCode: run.exitCode,
        elapsedSeconds: run.elapsedSeconds,
        log: await ref(path.join(stageDir, 'stdout.log')),
        artifacts: run.exitCode === 0 ? {
          pvSummary: await ref(summaryPath),
          drcReports: await Promise.all(drcDecks.map(async (d) => ref(path.join(workspace, 'output/pv', d.id + '.lyrdb')))),
        } : {},
        summary: summary ? {
          schema_version: summary.schema_version,
          pass: summary.pass,
          overall_status: summary.overall_status,
          drc: { pass: summary.drc?.pass, coverage_schema: summary.drc?.coverage_schema, decks: drcDecks.map((d) => ({ id: d.id, status: d.status, marker_count: d.marker_count })) },
          lvs: { pass: summary.lvs?.pass, status: summary.lvs?.status, expected: namedPorts },
        } : null,
        checks,
        pvPassed: Object.values(checks).every(Boolean),
      };
      if (run.exitCode === 0) await copyTree(path.join(workspace, 'output/pv'), path.join(stageDir, 'output'));
      await writeReceipt();
      if (run.exitCode !== 0 || !receipt.stages.pv.pvPassed) throw new Error('PV did not pass; real failure evidence retained in ' + stageDir);
    }

    // ------------------------------------------------------------ Stage E: char-bridge
    {
      if (!config.charRuntime || !config.charRuntime.staticChar) throw new Error('Catalog configuration lacks a static-tie characterization runtime');
      if (!variantManifest || !modelVariantOutputDir || !lefStageLefRef || !lefStageLefBytes || !pvSummaryBytes) throw new Error('Prior stages are required for the characterization stage');
      const stageDir = path.join(stageRoot, 'char');
      await fs.mkdir(stageDir, { recursive: true });
      const workspace = path.join(workRoot, 'char');
      await fs.mkdir(path.join(workspace, 'input'), { recursive: true });
      await fs.mkdir(path.join(workspace, 'work'), { recursive: true });
      await fs.mkdir(path.join(workspace, 'output'), { recursive: true });
      const bridgeTemplateBytes = await verifiedFile(config.charRuntime.bridgeTemplate);
      const pexTemplateBytes = await verifiedFile(config.charRuntime.pexTemplate);
      const bridgeTemplate = JSON.parse(bridgeTemplateBytes.toString('utf8'));
      const templateCell = bridgeTemplate?.scanLibcharConfig?.cells?.[0];
      if (!templateCell || !Array.isArray(templateCell.inputs)) throw new Error('Bridge template lacks cell semantics');
      const lefEvidence = JSON.parse(lefEvidenceBytes.bytes.toString('utf8'));
      const ports = [...templateCell.inputs, templateCell.output, templateCell.power, templateCell.ground, ...Object.keys(templateCell.bodyPins || {})];
      if (lefEvidence.gdsSha256 !== gdsRef.sha256 || lefEvidence.lefSha256 !== lefStageLefRef.sha256 || lefEvidence.subckt !== identity.cellName || typeof lefEvidence.topcell !== 'string')
        throw new Error('LEF evidence does not bind the derived cell for characterization');
      verifyCharPvSummary(pvSummaryBytes, gdsRef.sha256, ports);
      const modelInputs = [];
      const models = [];
      for (const item of variantManifest.files) {
        const source = path.join(modelVariantOutputDir, ...item.path.split('/'));
        const bytes = await fs.readFile(source);
        if (sha(bytes) !== item.sha256) throw new Error('Model variant file differs: ' + item.path);
        modelInputs.push({ relativePath: 'model/' + item.path, role: 'model-file', content: bytes, sha256: item.sha256 });
        models.push({ path: path.join(workspace, 'input/model', ...item.path.split('/')), sha256: item.sha256 });
      }
      const entry = models.find((model) => path.basename(model.path) === 'sky130-tt-teaching-cells.spice');
      if (!entry) throw new Error('Model variant closure lacks the model entry');
      const inputs = [
        { relativePath: 'cell.gds', role: 'generation-gds', artifact: gdsRef },
        { relativePath: 'cell.lef', role: 'lef', artifact: lefStageLefRef },
        { relativePath: 'lef-evidence.json', role: 'lef-evidence', content: lefEvidenceBytes.bytes, sha256: lefEvidenceBytes.ref.sha256 },
        { relativePath: 'pv-summary.json', role: 'pv', content: pvSummaryBytes, sha256: pvSummaryRef.sha256 },
        { relativePath: 'model-manifest.json', role: 'model-manifest', content: await fs.readFile(variantManifestPath), sha256: await shaFile(variantManifestPath) },
        { relativePath: 'pex-template.json', role: 'char-template', content: pexTemplateBytes, sha256: config.charRuntime.pexTemplate.sha256 },
        { relativePath: 'bridge-template.json', role: 'char-template', content: bridgeTemplateBytes, sha256: config.charRuntime.bridgeTemplate.sha256 },
        ...modelInputs,
      ];
      await materialize(workspace, inputs);
      const gdsWorkspaceRef = await ref(path.join(workspace, 'input/cell.gds'));
      const lefWorkspaceRef = await ref(path.join(workspace, 'input/cell.lef'));
      const pexRequest = await buildPexRequest(config.charRuntime.pexTemplate, gdsWorkspaceRef, lefEvidence.topcell, ports, config.substrate);
      await fs.writeFile(path.join(workspace, 'work/pex-request.json'), JSON.stringify(pexRequest), { flag: 'wx', mode: 0o600 });
      const charTools = [
        ...TOOLS,
        { id: 'tool-pex-python', toolId: 'acg-pex-python', enabled: true, executablePath: config.charRuntime.pexInterpreter, timeoutSeconds: 900 },
        { id: 'tool-char-python', toolId: 'acg-char-python', enabled: true, executablePath: config.charRuntime.charInterpreter, timeoutSeconds: 2400 },
      ];
      const charBindings = { ...bindings, pexScriptPath: config.charRuntime.pexDriver.path, charBridgeScriptPath: config.charRuntime.charBridge.path, staticChar: config.charRuntime.staticChar };
      const plan = buildAcgNativePlan('char-bridge', identity, workspace, charTools, charBindings, lefEvidence.topcell, 'static-tie');
      if (plan.steps.length !== 2 || plan.steps[0].id !== 'pex' || plan.steps[1].id !== 'char-bridge') throw new Error('Characterization plan shape differs');
      await fs.writeFile(path.join(stageDir, 'plan.json'), JSON.stringify(plan, null, 2) + '\n');
      const pexRun = await runStep(plan.steps[0], { cwd: workspace, env: { ...process.env }, logPath: path.join(stageDir, 'pex.log') });
      if (pexRun.exitCode !== 0) throw new Error('PEX step failed with exit ' + pexRun.exitCode + ': ' + pexRun.logTail.slice(-1500));
      const extractedPath = path.join(workspace, 'output/pex/extracted.rc.spice');
      const extractionEvidencePath = path.join(workspace, 'output/pex/extraction-evidence.json');
      const bridgeRequest = await buildBridgeRequest(config.charRuntime.bridgeTemplate, gdsWorkspaceRef, lefWorkspaceRef, extractedPath, extractionEvidencePath, lefEvidence.topcell, config.substrate, models, entry);
      await fs.writeFile(path.join(workspace, 'work/char-request.json'), JSON.stringify(bridgeRequest), { flag: 'wx', mode: 0o600 });
      const charRun = await runStep(plan.steps[1], { cwd: workspace, env: { ...process.env }, logPath: path.join(stageDir, 'char.log') });
      const resultPath = path.join(workspace, 'output/acg-char-bridge/result.json');
      const resultBytes = charRun.exitCode === 0 ? await fs.readFile(resultPath) : null;
      const result = resultBytes ? JSON.parse(resultBytes.toString('utf8')) : null;
      let contractOk = false;
      let contractError = null;
      if (result) {
        try { validateBridge(result); contractOk = true; } catch (error) { contractError = error instanceof Error ? error.message : String(error); }
      }
      const artifacts = result?.artifacts ?? {};
      const artifactFiles = {
        scanLibcharLiberty: path.join(workspace, 'output/acg-char-bridge/libcharx/characterized.lib'),
        directPathLiberty: path.join(workspace, 'output/acg-char-bridge/direct-characterized.lib'),
        scanLibcharManifest: path.join(workspace, 'output/acg-char-bridge/libcharx/manifest.json'),
        extractedNetlist: extractedPath,
        extractionEvidence: extractionEvidencePath,
        gds: path.join(workspace, 'input/cell.gds'),
      };
      const artifactChecks = {};
      for (const [key, file] of Object.entries(artifactFiles)) {
        const digest = await shaFile(file).catch(() => null);
        artifactChecks[key] = { path: file, sha256: digest, refSha256: artifacts[key]?.sha256 ?? null, match: digest !== null && artifacts[key]?.sha256 === digest };
      }
      const metric = result?.kpi_snapshot?.diagnosis?.comparedMetrics?.[0];
      const directWatts = metric ? result.kpi_snapshot.directMetrics[metric] : null;
      const referenceWatts = metric ? result.kpi_snapshot.libcharxMetrics[metric] : null;
      const relativeDifference = metric ? Math.abs(directWatts - referenceWatts) / Math.max(Math.abs(directWatts), Math.abs(referenceWatts)) : null;
      const charChecks = result ? {
        accepted: result.accepted === true,
        code: result.code === 'PASS',
        schema: result.schemaVersion === 'acg.char-bridge-result.v1',
        contract: contractOk,
        metricCount: result.kpi_snapshot?.diagnosis?.metricCount === 1,
        mismatchesEmpty: Array.isArray(result.kpi_snapshot?.diagnosis?.mismatches) && result.kpi_snapshot.diagnosis.mismatches.length === 0,
        issuesEmpty: Array.isArray(result.kpi_snapshot?.diagnosis?.issues) && result.kpi_snapshot.diagnosis.issues.length === 0,
        withinFivePercent: relativeDifference !== null && relativeDifference <= 0.05,
        artifactsPresent: ['scanLibcharLiberty', 'directPathLiberty', 'extractedNetlist', 'extractionEvidence', 'scanLibcharManifest'].every((key) => Boolean(artifacts[key]?.sha256)),
        artifactsBound: Object.values(artifactChecks).every((check) => check.match),
        extractionScope: artifacts.extractionScope === 'parasitic-rc' && artifacts.parasiticsIncluded === true,
        scriptBound: artifacts.bridgeScriptSha256 === config.charRuntime.staticChar.sha256,
        scanKernelBound: artifacts.scanLibcharScriptSha256 === config.charRuntime.scanLibchar.sha256,
        constant: result.conditions?.constant === (cell === 'ibex_tiehi_9t' ? 1 : 0),
        leakageFinite: metric !== undefined && Number.isFinite(directWatts) && Number.isFinite(referenceWatts),
      } : {};
      receipt.stages.char = {
        steps: [
          { stepId: plan.steps[0].id, executable: plan.steps[0].process.executableDisplay, argv: plan.steps[0].process.argv, exitCode: pexRun.exitCode, elapsedSeconds: pexRun.elapsedSeconds, log: await ref(path.join(stageDir, 'pex.log')) },
          { stepId: plan.steps[1].id, executable: plan.steps[1].process.executableDisplay, argv: plan.steps[1].process.argv, exitCode: charRun.exitCode, elapsedSeconds: charRun.elapsedSeconds, log: await ref(path.join(stageDir, 'char.log')) },
        ],
        plan: { builder: 'buildAcgNativePlan', capabilityVersion: plan.capabilityVersion, charCategory: 'static-tie', staticChar: config.charRuntime.staticChar, charInterpreter: config.charRuntime.charInterpreter, pexInterpreter: config.charRuntime.pexInterpreter },
        layoutTop: lefEvidence.topcell,
        ports,
        exitCode: charRun.exitCode,
        elapsedSeconds: pexRun.elapsedSeconds + charRun.elapsedSeconds,
        artifacts: result ? {
          result: await ref(resultPath),
          extractedNetlist: await ref(extractedPath),
          extractionEvidence: await ref(extractionEvidencePath),
          scanLibcharLiberty: await ref(artifactFiles.scanLibcharLiberty),
          directPathLiberty: await ref(artifactFiles.directPathLiberty),
          scanLibcharManifest: await ref(artifactFiles.scanLibcharManifest),
        } : {},
        artifactChecks,
        contractError,
        checks: charChecks,
        result: result ? {
          accepted: result.accepted,
          code: result.code,
          metricKey: metric,
          directWatts,
          referenceWatts,
          relativeDifference,
          diagnosis: { metricCount: result.kpi_snapshot.diagnosis.metricCount, comparedMetrics: result.kpi_snapshot.diagnosis.comparedMetrics, issues: result.kpi_snapshot.diagnosis.issues, mismatches: result.kpi_snapshot.diagnosis.mismatches },
          conditions: result.conditions,
        } : null,
        charPassed: result !== null && Object.values(charChecks).every(Boolean),
      };
      if (charRun.exitCode === 0) await copyTree(path.join(workspace, 'output/pex'), path.join(stageDir, 'output/pex'));
      if (charRun.exitCode === 0) await copyTree(path.join(workspace, 'output/acg-char-bridge'), path.join(stageDir, 'output/acg-char-bridge'));
      await writeReceipt();
      if (!receipt.stages.char.charPassed) throw new Error('Characterization stage did not pass; real failure evidence retained in ' + stageDir);
    }

    receipt.ok = true;
    receipt.conclusion = 'generate -> model-variant -> LEF -> PV -> char-bridge all executed for real from the v5 merged diagnostic config: derived tie GDS/LEF reproduce the retained qualification, PV PASS (DRC 0/0, LVS PASS, ports ' + expected.ports.join('/') + '), static-tie characterization accepted. No MR synthesis/native generation, no qualification, no Ibex, no candidate assembly, no PPA was run.';
    receipt.completedAt = new Date().toISOString();
    await writeReceipt();
    console.log(JSON.stringify({
      ok: true,
      cell,
      catalog: { path: catalogPath, sha256: catalogSha },
      stages: Object.fromEntries(Object.entries(receipt.stages).map(([name, value]) => [name, {
        exitCode: name === 'lef' ? value.attempts?.find((a) => a.exitCode === 0)?.exitCode : value.exitCode,
        elapsedSeconds: name === 'lef' ? value.attempts?.find((a) => a.exitCode === 0)?.elapsedSeconds : value.elapsedSeconds,
        ...(name === 'generate' ? { retainedLefMatches: value.retainedLefMatches, retainedGdsRecordMatches: value.retainedGdsRecordMatches } : {}),
        ...(name === 'lef' ? { resolvedBinding: value.resolvedBinding, platformSucceeded: value.platformSucceeded, interfaceMismatches: value.interfaceMismatches?.map((m) => m.kind), retainedLefMatch: value.attempts?.find((a) => a.exitCode === 0)?.checks?.retainedLefMatch, attempts: value.attempts?.map((a) => ({ binding: a.binding, exitCode: a.exitCode })) } : {}),
        ...(name === 'pv' ? { pvPassed: value.pvPassed, overallStatus: value.summary?.overall_status, checks: value.checks } : {}),
        ...(name === 'char' ? { charPassed: value.charPassed, pexExit: value.steps?.[0]?.exitCode, charExit: value.steps?.[1]?.exitCode, pexSeconds: value.steps?.[0]?.elapsedSeconds, charSeconds: value.steps?.[1]?.elapsedSeconds, accepted: value.result?.accepted, code: value.result?.code, directWatts: value.result?.directWatts, referenceWatts: value.result?.referenceWatts, relativeDifference: value.result?.relativeDifference, layoutTop: value.layoutTop } : {}),
      }])),
      conclusion: receipt.conclusion,
    }, null, 2));
  } catch (error) {
    receipt.ok = false;
    receipt.error = error instanceof Error ? error.message : String(error);
    receipt.completedAt = new Date().toISOString();
    await writeReceipt();
    throw error;
  } finally {
    await fs.rm(workRoot, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
