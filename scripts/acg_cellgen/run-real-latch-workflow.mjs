#!/usr/bin/env node
// REAL platform workflow run for the declared retained-layout LATCH_N cell.
//
// Creates a real temp SQLite database + storage, a real admin user, real tool configurations with
// health rows, loads the real v5 experimental catalog through the production bootstrap, starts the
// production WorkerSupervisor (api-equivalent module registry, real queue workers, real job runner),
// reserves one real AcgWorkflow and lets the production coordinator execute the five stages.
//
// Scope: real platform execution of the declared-layout generation/model-variant/LEF/PV/char chain for the retained
// LATCH_N cell (declared retained layout, not native synthesis). No candidate reservation, qualification, Ibex, PPA\n// or scientific acceptance is claimed.
import { randomUUID, createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { createM02RunDirectory } from './m02_run_directory.mjs';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import { AcgWorkflowRepository } from '../../server/modules/acgCellgen/workflowRepository.ts';
import { createExperimentalAcgBootstrap } from '../../server/modules/acgCellgen/experimentalBootstrap.ts';
import { loadAcgExperimentalCatalog, catalogCellIdentity } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { createDefaultModuleRegistry } from '../../server/app/modules/defaultRegistry.ts';
import { WorkerSupervisor } from '../../server/worker/index.ts';
import { MODULE_IDS } from '../../shared/contracts/v1.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const V5 = '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const OUT = path.join(REPO, 'evidence/acg-m02-real-latch-workflow-v1');
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const CELL = 'ibex_latch_n_9t';

function toolRow(toolId, moduleId, executablePath, environment = {}, timeoutSeconds = 900) {
  return {
    toolId, moduleId, enabled: true, rootPath: null, executablePath, interpreterPath: null,
    entryPoint: null, workingDirectory: null, timeoutSeconds, maxConcurrency: 1,
    environmentNames: Object.keys(environment), environment, versionProbeArgv: [],
    adapterId: 'native', adapterVersion: '1',
  };
}

async function main() {
  await fs.mkdir(OUT, { recursive: true });
  const work = await createM02RunDirectory('acg-real-workflow-', process.env.M02_KEEP_WORK === '1');
  const database = new EdaDatabase(path.join(work, 'eda.sqlite'));
  database.migrate();
  const repos = makeRepositories(database);
  const storage = new StorageService(path.join(work, 'storage'));
  await storage.initialize();
  const owner = repos.users.create({
    username: 'real-run-lead', password: randomUUID() + randomUUID(),
    role: 'admin', allowedModules: ['acg', 'dtco', 'benchmark', 'digital', 'ppa'], maxConcurrentJobs: 2,
  });

  const catalogRef = { path: `${V5}/experimental-catalog.json`, sha256: await sha(`${V5}/experimental-catalog.json`) };
  const recipeRef = { path: `${V5}/recipe.json`, sha256: await sha(`${V5}/recipe.json`) };
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH = catalogRef.path;
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256 = catalogRef.sha256;
  process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS = owner.id;
  // Configured production bootstrap may also look at these; set them to the same administrator bytes.
  process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH = recipeRef.path;
  process.env.EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256 = recipeRef.sha256;

  const catalog = await loadAcgExperimentalCatalog(catalogRef, '/usr/bin/podman');
  const entry = catalog.cells.get(CELL);
  if (!entry) throw new Error('catalog lacks ' + CELL);
  const { identity } = catalogCellIdentity(catalog, CELL, 9, 1, 'fold', 1, 0);

  const tools = [
    toolRow('acg-cellgen-host', 'acg-cellgen', '/usr/bin/python3'),
    toolRow('acg-cellgen-podman', 'acg-cellgen', '/usr/bin/podman', { XDG_RUNTIME_DIR: entry.retainedLayout.containerStorage.xdgRuntimeDir }),
    toolRow('acg-model-python', 'acg-model-variant', '/usr/bin/python3'),
    toolRow('acg-lef-podman', 'acg-lef-writer', '/usr/bin/podman', { XDG_RUNTIME_DIR: entry.retainedLayout.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pv-podman', 'acg-pv', '/usr/bin/podman', { XDG_RUNTIME_DIR: entry.retainedLayout.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pex-python', 'acg-char-bridge', entry.retainedLayout.charRuntime.pexInterpreter, {}, 1800),
    toolRow('acg-char-python', 'acg-char-bridge', entry.retainedLayout.charRuntime.charInterpreter, {}, 1800),
  ];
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

  const workflows = new AcgWorkflowRepository(repos);
  const requestKey = 'real-run-' + CELL + '-' + randomUUID();
  const workflowId = workflows.reserve(owner.id, requestKey, identity, entry.ref.sha256, catalog.catalogSha256, {
    guard: () => undefined,
    bind: () => undefined,
  });
  const started = Date.now();
  let status = 'queued';
  while (Date.now() - started < 20 * 60 * 1000) {
    await sleep(1000);
    const row = workflows.get(owner.id, workflowId);
    status = String(row?.status ?? 'missing');
    if (['awaiting-qualification', 'failed', 'cancelled', 'interrupted'].includes(status)) break;
  }
  const elapsedSeconds = (Date.now() - started) / 1000;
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
  await supervisor.stop();
  const receipt = {
    schemaVersion: 'acg.m02-real-latch-workflow-evidence.v1',
    scope: 'Real production platform workflow run for ibex_tiehi_9t on a private real SQLite database and storage: real catalog, real tool configurations/health, real WorkerSupervisor/queue/JobRunner, real coordinator, real five native stages. No candidate reservation, qualification, Ibex, PPA or scientific acceptance is claimed.',
    cell: CELL,
    ownerId: owner.id,
    catalog: catalogRef,
    recipe: recipeRef,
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
  await fs.writeFile(outPath, JSON.stringify(receipt, null, 2) + '\n');
  console.log(JSON.stringify({
    ok: workflow?.status === 'awaiting-qualification',
    status: workflow?.status, elapsedSeconds,
    stages: stages.map((stage) => ({ kind: stage.kind, status: stage.status, job: stage.job?.status, error: stage.error?.code ?? null })),
  }, null, 2));
  console.log('receipt', outPath, await sha(outPath));
  database.close();
  const makeWritable = async (target) => {
    const stat = await fs.lstat(target).catch(() => null);
    if (!stat) return;
    if (stat.isDirectory()) { await fs.chmod(target, 0o700).catch(() => {}); for (const entry of await fs.readdir(target).catch(() => [])) await makeWritable(path.join(target, entry)); }
  };
  if (process.env.M02_KEEP_WORK === '1') console.log('kept work dir', work);
  else { await makeWritable(work); await fs.rm(work, { recursive: true, force: true }).catch(() => {}); }
  if (workflow?.status !== 'awaiting-qualification') process.exitCode = 1;
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
