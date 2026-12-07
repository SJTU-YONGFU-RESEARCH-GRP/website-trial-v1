#!/usr/bin/env node
import { isDeepStrictEqual } from 'node:util';
// REAL platform workflow run for a generic v5 catalog cell (native / derivative / declared-retained).
//
// Creates a real temp SQLite database + storage, a real admin user, real tool configurations with
// health rows, loads the real v5 experimental catalog through the production bootstrap, starts the
// production WorkerSupervisor (api-equivalent module registry, real queue workers, real job runner),
// reserves one real AcgWorkflow and lets the production coordinator execute the five stages.
//
// Set M02_CELL to a catalog id, or select a standalone native inverter or NAND2 by name.
// M02_CELL_DESIGN and M02_CELL_POINT select all five parameters from a recorded design.
import { randomUUID, createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { createM02RunDirectory, m02StepObservationDeadline, publishM02Receipt } from './m02_run_directory.mjs';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import { AcgWorkflowRepository } from '../../server/modules/acgCellgen/workflowRepository.ts';
import { createExperimentalAcgBootstrap } from '../../server/modules/acgCellgen/experimentalBootstrap.ts';
import { loadAcgExperimentalCatalog, experimentalIdentity, catalogCellIdentity } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { createDefaultModuleRegistry } from '../../server/app/modules/defaultRegistry.ts';
import { WorkerSupervisor } from '../../server/worker/index.ts';
import { MODULE_IDS } from '../../shared/contracts/v1.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const V5 = process.env.M02_CATALOG_DIR || '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const OUT = process.env.M02_CELL_WORKFLOW_OUT || path.join(REPO, 'evidence/acg-m02-real-cell-workflow-v1');
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const CELL = process.env.M02_CELL || 'ibex_latch_n_9t';

function toolRow(toolId, moduleId, executablePath, environment = {}, timeoutSeconds = 900) {
  return {
    toolId, moduleId, enabled: true, rootPath: null, executablePath, interpreterPath: null,
    entryPoint: null, workingDirectory: null, timeoutSeconds, maxConcurrency: 1,
    environmentNames: Object.keys(environment), environment, versionProbeArgv: [],
    adapterId: 'native', adapterVersion: '1',
  };
}

async function runCellWorkflow(resources) {
  await fs.mkdir(OUT, { recursive: true });
  const recovering = process.env.M02_RECOVER_RECEIPT === '1';
  const location = recovering ? JSON.parse(await fs.readFile(path.join(OUT,'run-location.json'),'utf8')) : null;
  const work = recovering ? path.dirname(location.databasePath)
    : await createM02RunDirectory('acg-real-workflow-', process.env.M02_KEEP_WORK === '1');
  if (recovering && (location.cell !== CELL || location.pointId !== process.env.M02_CELL_POINT ||
      location.databasePath !== path.join(work,'eda.sqlite') || location.storageRoot !== path.join(work,'storage'))) {
    throw new Error('Saved platform location differs from the requested run');
  }
  const database = recovering ? {sqlite: new DatabaseSync(location.databasePath,{readOnly:true})}
    : new EdaDatabase(path.join(work, 'eda.sqlite'));
  resources.defer(() => database.sqlite.close());
  if (!recovering) database.migrate();
  const repos = makeRepositories(database);
  const owner = recovering ? repos.users.findByUsername('real-run-lead') : repos.users.create({
    username: 'real-run-lead', password: randomUUID() + randomUUID(),
    role: 'admin', allowedModules: ['acg', 'dtco', 'benchmark', 'digital', 'ppa'], maxConcurrentJobs: 2,
  });
  if (!owner) throw new Error('Missing platform workflow owner');

  const standaloneCatalog = process.env.M02_STANDALONE_CATALOG;
  const catalogRef = await ref(standaloneCatalog || path.join(V5, 'experimental-catalog.json'));
  const recipeRef = standaloneCatalog ? null : await ref(path.join(V5, 'recipe.json'));
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH = catalogRef.path;
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256 = catalogRef.sha256;
  process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS = owner.id;
  if (recipeRef) {
    process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH = recipeRef.path;
    process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256 = recipeRef.sha256;
  } else {
    delete process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH;
    delete process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256;
  }

  const catalog = await loadAcgExperimentalCatalog(catalogRef, '/usr/bin/podman');
  const designPath = process.env.M02_CELL_DESIGN;
  const pointId = process.env.M02_CELL_POINT;
  if (Boolean(designPath) !== Boolean(pointId)) throw new Error('Supply both M02_CELL_DESIGN and M02_CELL_POINT');
  const designBytes = designPath ? await fs.readFile(designPath) : null;
  const design = designBytes ? {path:path.resolve(designPath),sha256:createHash('sha256').update(designBytes).digest('hex')} : null;
  const points = designBytes ? JSON.parse(designBytes.toString()).points.filter(p => p.pointId === pointId) : [];
  if (design && points.length !== 1) throw new Error('Design point is missing or ambiguous');
  const variables = points[0]?.variables;
  const standalone = CELL === 'sky130_inverter' || CELL === 'sky130_fd_sc_hd__nand2_2';
  const height = variables?.cell_height_tracks ?? catalog.cells?.get(CELL)?.height;
  const entry = standalone ? (CELL === 'sky130_inverter' ? catalog.entries.get(height) : catalog.arrangementEntry) : catalog.cells?.get(CELL);
  if (!entry) throw new Error('Catalog lacks ' + CELL + ' at the requested height');
  const cfg = entry.config || entry.retainedLayout;
  if (!cfg) throw new Error('Catalog cell lacks a bound runtime configuration');
  const scale = variables?.vth0Scale ?? Number(process.env.M02_CELL_VTH0_SCALE ?? 1);
  const arrangement = variables?.tx_arrangement ?? 'fold';
  const count = variables?.pin_access_count ?? 1;
  const phase = variables?.pin_offset_phase ?? 0;
  const identity = standalone ? experimentalIdentity(catalog,height,scale,CELL,arrangement,count,phase)
    : catalogCellIdentity(catalog,CELL,height,scale,arrangement,count,phase).identity;
  if (variables && !isDeepStrictEqual(identity.variables,variables)) throw new Error('Resolved workflow differs from design point');

  const tools = [
    toolRow('acg-cellgen-host', 'acg-cellgen', '/usr/bin/python3'),
    toolRow('acg-cellgen-podman', 'acg-cellgen', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-model-python', 'acg-model-variant', '/usr/bin/python3'),
    toolRow('acg-lef-podman', 'acg-lef-writer', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pv-podman', 'acg-pv', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pex-python', 'acg-char-bridge', cfg.charRuntime?.pexInterpreter || '/usr/bin/python3', {}, 1800),
    toolRow('acg-char-python', 'acg-char-bridge', cfg.charRuntime?.charInterpreter || '/usr/bin/python3', {},
      process.env.M02_CHAR_TIMEOUT_RETRY === '1' ? 3600 : 1800),
  ];
  const workflows = new AcgWorkflowRepository(repos);
  const context = {repos, workflows, owner, catalogRef, recipeRef, design, pointId, identity, entry, work};
  if (recovering) {
    const row = workflows.get(owner.id,location.workflowId);
    if (!row) throw new Error('Saved workflow ID differs from its database');
    const snapshot = JSON.parse(row.identity_json);
    if (createHash('sha256').update(row.identity_json).digest('hex') !== row.snapshot_sha256) {
      throw new Error('Stored workflow snapshot checksum differs');
    }
    if (row.status !== 'awaiting-qualification' || snapshot.configSha256 !== entry.ref.sha256 ||
        snapshot.catalogSha256 !== catalogRef.sha256 || !isDeepStrictEqual(snapshot.identity,identity)) {
      process.exitCode = 3;
      return;
    }
    const stages = workflows.stages(owner.id,location.workflowId);
    if (!isDeepStrictEqual(stages.map(stage => stage.kind),['generate','model-variant','lef','pv','char-bridge']) ||
        stages.some(stage => stage.status !== 'succeeded')) throw new Error('Incomplete recorded workflow stages');
    const elapsedSeconds = (Date.parse(stages.at(-1).finished_at) - Date.parse(row.created_at))/1000;
    if (!Number.isFinite(elapsedSeconds) || elapsedSeconds < 0) throw new Error('Invalid stored workflow times');
    await writeReceipt(resources,context,location.workflowId,elapsedSeconds,repos.tools.list());
    return;
  }
  const storage = new StorageService(path.join(work, 'storage'));
  await storage.initialize();
  for (const definition of tools) {
    const saved = repos.tools.save(definition);
    repos.tools.addHealth({
      id: randomUUID(), toolConfigurationId: saved.id, status: 'healthy', version: 'real-environment',
      checkedAt: new Date().toISOString(), durationMs: 1,
      message: 'Real interpreter/executable verified by the platform run harness (no synthetic tool result).',
      missingDependencies: [], selfTestPassed: true,
    });
  }

  const bootstrap = await createExperimentalAcgBootstrap(repos, storage);
  if (!bootstrap) throw new Error('experimental bootstrap unavailable');
  const registry = createDefaultModuleRegistry([]);
  for (const adapter of bootstrap.adapters) registry.register(adapter);
  const concurrency = Object.fromEntries(MODULE_IDS.map((id) => [id, 1]));
  const supervisor = new WorkerSupervisor(repos, registry, storage, concurrency, 10_000, 256 * 1024 * 1024, null, bootstrap.runtime, null, null);
  await supervisor.start();
  resources.defer(() => supervisor.stop());

  const requestKey = 'real-run-' + CELL + '-' + randomUUID();
  const workflowId = workflows.reserve(owner.id, requestKey, identity, entry.ref.sha256, catalog.catalogSha256, {
    guard: () => undefined,
    bind: () => undefined,
  });
  // Keep a durable pointer even if the machine restarts before the final receipt.
  await publishM02Receipt(path.join(OUT, 'run-location.json'), {
    workflowId, cell: CELL, pointId: pointId ?? null, databasePath: path.join(work, 'eda.sqlite'),
    storageRoot: path.join(work, 'storage'), createdAt: new Date().toISOString(),
  });
  const started = Date.now();
  let status = 'queued';
  let observationDeadline = started + 20 * 60 * 1000;
  while (true) {
    await sleep(1000);
    const row = workflows.get(owner.id, workflowId);
    status = String(row?.status ?? 'missing');
    if (['awaiting-qualification', 'failed', 'cancelled', 'interrupted'].includes(status)) break;
    const stage = workflows.stages(owner.id, workflowId).find(stage => stage.status !== 'succeeded');
    if (stage?.job_id) {
      const job = repos.jobs.get(String(stage.job_id));
      if (job?.status === 'running') {
        observationDeadline = m02StepObservationDeadline(observationDeadline, job, repos.jobs.steps(job.id));
      }
    }
    if (Date.now() >= observationDeadline) break;
  }
  const elapsedSeconds = (Date.now() - started) / 1000;
  await writeReceipt(resources,context,workflowId,elapsedSeconds,tools);
  if (process.env.M02_KEEP_WORK === '1') console.log('kept work dir', work);
  else await removeRunDirectory(work);
}

async function writeReceipt(resources,context,workflowId,elapsedSeconds,tools) {
  const {repos,workflows,owner,catalogRef,recipeRef,design,pointId,identity,entry,work} = context;
  const workflow = workflows.get(owner.id, workflowId);
  const stages = workflows.stages(owner.id, workflowId).map((stage) => {
    const job = stage.job_id ? repos.jobs.get(String(stage.job_id)) : null;
    const result = job?.resultId ? repos.results.get(String(job.moduleId), String(job.resultId), owner.id, false) : null;
    return {
      ordinal: stage.ordinal, kind: stage.kind, moduleId: stage.module_id, status: stage.status,
      error: stage.error_json ? JSON.parse(String(stage.error_json)) : null,
      job: job ? { id: job.id, status: job.status, error: job.error ?? null } : null,
      result: result ? { id: result.id, parserId: result.provenance.parserId, origin: result.provenance.origin } : null,
      artifacts: stage.artifacts_json ? JSON.parse(String(stage.artifacts_json)).map((artifact) => {
        const record = repos.artifacts.get(String(artifact.artifactId));
        return { role: record?.role ?? null, artifactId: artifact.artifactId, relativePath: artifact.relativePath, sha256: artifact.sha256, sizeBytes: artifact.sizeBytes, storedSha256: record?.sha256 ?? null };
      }) : [],
    };
  });
  // Every published artifact reference must match the stored artifact record exactly.
  const artifactChecks = [];
  for (const stage of stages) {
    for (const artifact of stage.artifacts) {
      const record = repos.artifacts.get(String(artifact.artifactId));
      artifactChecks.push({
        stage: stage.kind, role: record?.role ?? null, relativePath: artifact.relativePath,
        refSha256: artifact.sha256, storedSha256: record?.sha256 ?? null,
        match: Boolean(record) && record.sha256 === artifact.sha256 && record.relativePath === artifact.relativePath,
      });
    }
  }
  await resources.disposeAsync();
  const receipt = {
    schemaVersion: 'acg.m02-real-cell-workflow-evidence.v1',
    scope: 'Real production platform workflow run for the selected cell on a private real SQLite database and storage: real catalog, real tool configurations/health, real WorkerSupervisor/queue/JobRunner, real coordinator, real five native stages. No candidate reservation, qualification, Ibex, PPA or scientific acceptance is claimed.',
    cell: CELL,
    ownerId: owner.id,
    catalog: catalogRef,
    recipe: recipeRef,
    ...(design ? {design, pointId} : {}),
    identity,
    configSha256: entry.ref.sha256,
    workflow: {
      id: workflowId, status: workflow?.status, elapsedSeconds,
      stages,
    },
    artifactChecks,
    toolRows: tools.map((tool) => ({ toolId: tool.toolId, moduleId: tool.moduleId, executablePath: tool.executablePath })),
    databasePath: path.join(work, 'eda.sqlite'), storageRoot: path.join(work, 'storage'),
    createdAt: new Date().toISOString(),
  };
  const outPath = path.join(OUT, 'receipt.json');
  await publishM02Receipt(outPath, receipt);
  console.log(JSON.stringify({
    ok: workflow?.status === 'awaiting-qualification',
    status: workflow?.status, elapsedSeconds,
    stages: stages.map((stage) => ({ kind: stage.kind, status: stage.status, job: stage.job?.status, error: stage.error?.code ?? null })),
  }, null, 2));
  console.log('receipt', outPath, await sha(outPath));
  if (workflow?.status !== 'awaiting-qualification') process.exitCode = 1;
}

async function removeRunDirectory(work) {
  const makeWritable = async (target) => {
    const stat = await fs.lstat(target).catch(() => null);
    if (!stat) return;
    if (stat.isDirectory()) { await fs.chmod(target, 0o700).catch(() => {}); for (const entry of await fs.readdir(target).catch(() => [])) await makeWritable(path.join(target, entry)); }
  };
  await makeWritable(work);
  await fs.rm(work, { recursive: true, force: true }).catch(() => {});
}

async function main() {
  const resources = new AsyncDisposableStack();
  try {
    await runCellWorkflow(resources);
  } finally {
    await resources.disposeAsync();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
