#!/usr/bin/env node
// REAL production library preparation for the native-derivative TIEHI cell.
//
// Starts the production stack (real SQLite, storage, admin user, real healthy tool configurations,
// real experimental bootstrap, real WorkerSupervisor with the real library-preparation coordinator,
// real ACG workflow coordinator), then submits a REAL acg.research-library-requirements.v3 singleton
// requirement for ibex_tiehi_9t with the real recipe settings (assembly + native profiles + reference
// Liberty). The platform itself reserves and executes the cell workflow, matches the requirement with
// the official Liberty anchor + measured evidence (5% gate), and assembles the research library.
//
// Scope: one catalog cell, real execution. Qualification, Ibex, PPA and scientific acceptance are NOT claimed.
import { preparationFailureDetails, preparationProgressQuery, summarizePreparation, waitForPreparation } from './m02_wait_library_preparation.mjs';
import { exportLibrary } from './m02-export-library.mjs';
import { execFileSync } from 'node:child_process';
import { DatabaseSync } from 'node:sqlite';
import { fileURLToPath } from 'node:url';
import { isDeepStrictEqual } from 'node:util';
import { randomUUID, createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { homedir } from 'node:os';
import { createM02RunDirectory, publishM02Receipt } from './m02_run_directory.mjs';
import { EdaDatabase } from '../../server/app/db/database.ts';
import { makeRepositories } from '../../server/app/db/repositories.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import { AcgWorkflowRepository } from '../../server/modules/acgCellgen/workflowRepository.ts';
import { LibraryPreparation, preparationSettled } from '../../server/modules/acgCellgen/libraryPreparation.ts';
import { createLibraryPreparationCoordinator } from '../../server/modules/acgCellgen/libraryPreparationCoordinator.ts';
import { createExperimentalAcgBootstrap } from '../../server/modules/acgCellgen/experimentalBootstrap.ts';
import { loadAcgExperimentalCatalog } from '../../server/modules/acgCellgen/experimentalCatalog.ts';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { resolveCandidateWorkflowInputs } from '../../server/modules/acgCellgen/candidateWorkflowInputs.ts';
import { candidateLibertyProjection } from '../../server/modules/acgCellgen/candidateAssembly.ts';
import { matchLibraryRequirements } from '../../server/modules/acgCellgen/libraryRequirements.ts';
import { assembleResearchLibrary } from '../../server/modules/acgCellgen/researchLibraryAssembly.ts';
import { createDefaultModuleRegistry } from '../../server/app/modules/defaultRegistry.ts';
import { WorkerSupervisor } from '../../server/worker/index.ts';
import { loadConfig } from '../../server/app/config.ts';

const REPO = '/home/duhaochen/website-trial-v1';
const V5 = process.env.M02_CATALOG_DIR || '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5';
const OUT = process.env.M02_LIBRARY_OUT || path.join(REPO, 'evidence/acg-m02-real-library-preparation-v1');
const EXPECT = process.env.M02_LIBRARY_EXPECT || 'constructed';
const sha = async (file) => createHash('sha256').update(await fs.readFile(file)).digest('hex');
const ref = async (file) => ({ path: file, sha256: await sha(file) });
const coordinate = process.env.M02_LIBRARY_COORDINATE;
if (coordinate && !['h7-v095', 'h7-v105', 'h9-v095', 'h9-v105'].includes(coordinate)) {
  throw new Error('Unsupported library coordinate');
}
if (coordinate && (process.env.M02_LIBRARY_MANIFEST || process.env.M02_LIBRARY_CELLS)) {
  throw new Error('Coordinate runs use the full manifest from the selected recipe point');
}
const CELLS = (process.env.M02_LIBRARY_CELLS || 'tiehi').split(',').map((value) => value.trim()).filter(Boolean);
const CELL_IDS = {
  inv: { id: 'ibex_inv_9t', fn: 'INV', off: 'sky130_fd_sc_hd__inv_1' },
  nand2: { id: 'ibex_nand2_9t', fn: 'NAND2', off: 'sky130_fd_sc_hd__nand2_1' },
  buf: { id: 'ibex_buffer_9t', fn: 'BUF', off: 'sky130_fd_sc_hd__buf_1' },
  tiehi: { id: 'ibex_tiehi_9t', fn: 'TIEHI', off: 'sky130_fd_sc_hd__conb_1' },
  tielo: { id: 'ibex_tielo_9t', fn: 'TIELO', off: 'sky130_fd_sc_hd__conb_1' },
  latch_n: { id: 'ibex_latch_n_9t', fn: 'LATCH_N', off: 'research_hierarchical_latch' },
  dff_reset: { id: 'ibex_dff_reset_9t', fn: 'DFF_RESET', off: 'research_nand_dff_reset_v1' },
  dff_set: { id: 'ibex_dff_set_9t', fn: 'DFF_SET', off: 'research_nand_dff_set_v1' },
};

function toolRow(toolId, moduleId, executablePath, environment = {}, timeoutSeconds = 900) {
  return {
    toolId, moduleId, enabled: true, rootPath: null, executablePath, interpreterPath: null,
    entryPoint: null, workingDirectory: null, timeoutSeconds, maxConcurrency: 1,
    environmentNames: Object.keys(environment), environment, versionProbeArgv: [],
    adapterId: 'native', adapterVersion: '1',
  };
}
async function makeWritable(target) {
  const stat = await fs.lstat(target).catch(() => null);
  if (!stat) return;
  if (stat.isDirectory()) {
    await fs.chmod(target, 0o700).catch(() => {});
    for (const entry of await fs.readdir(target).catch(() => [])) await makeWritable(path.join(target, entry));
  }
}

async function main(retryAdmitted = process.env.M02_RETRY_ADMITTED_LIBRARY === '1') {
  const admissionPath=process.env.M02_LIBRARY_ADMISSION;
  const verifyQueueOnly = process.env.M02_VERIFY_QUEUE_ONLY === '1';
  if (verifyQueueOnly && !admissionPath && !coordinate) throw new Error('Queue inspection requires a stored admission or coordinate');
  if (!verifyQueueOnly) await fs.mkdir(OUT, { recursive: true });
  const admission=admissionPath ? JSON.parse(await fs.readFile(admissionPath,'utf8')) : null;
  const admitted=admission?.point?.preparation;
  const height=admitted?.variables?.cell_height_tracks ?? (coordinate?.startsWith('h7-')?7:9);
  const CELL=process.env.M02_LIBRARY_CELL || 'ibex_tiehi_'+height+'t';
  if(admission && (!admitted?.id || !admission.queue?.ownerId || coordinate || process.env.M02_LIBRARY_MANIFEST || process.env.M02_LIBRARY_CELLS))
    throw new Error('Expected a durable sampled library admission without coordinate overrides');
  const checkpointPath = path.join(OUT,'coordinate-queue.json');
  const durable = Boolean(coordinate && !admission && process.env.M02_LIBRARY_KEEP_WORK === '1');
  let checkpoint = null;
  if (durable) {
    try { checkpoint = JSON.parse(await fs.readFile(checkpointPath,'utf8')); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
    if (checkpoint && (checkpoint.coordinate !== coordinate ||
        path.dirname(checkpoint.work) !== path.join(homedir(),'dtco-m2-inputs','platform-runs') ||
        !path.basename(checkpoint.work).startsWith('acg-real-library-'))) throw new Error('Different coordinate queue');
    if (checkpoint) await fs.access(path.join(checkpoint.work,'eda.sqlite'));
  }
  if (verifyQueueOnly && !admission && !checkpoint) throw new Error('Coordinate queue has not been recorded');
  const work = admission ? path.dirname(admission.queue.databasePath) : checkpoint?.work ??
    await createM02RunDirectory('acg-real-library-', process.env.M02_LIBRARY_KEEP_WORK === '1');
  const privateDir = path.join(work, 'private');
  if(admission){
    if(!path.isAbsolute(work) || path.join(work,'eda.sqlite')!==admission.queue.databasePath ||
       path.join(work,'storage')!==admission.queue.storageRoot)throw new Error('Invalid stored queue locations');
    await fs.access(admission.queue.databasePath);
  }else if (!checkpoint) await fs.mkdir(privateDir, { mode: 0o700 });
  const filename = path.join(work, 'eda.sqlite');
  const reader = verifyQueueOnly ? new DatabaseSync(filename, { readOnly: true }) : null;
  const database = reader ? { sqlite: reader } : new EdaDatabase(filename);
  if (!reader) database.migrate();
  const repos = makeRepositories(database);
  const storage = new StorageService(path.join(work, 'storage'));
  if (reader) await storage.openExistingRoot();
  else await storage.initialize();
  const owner = admission ? repos.users.get(admission.queue.ownerId) : checkpoint ? repos.users.get(checkpoint.owner) : repos.users.create({
    username: 'real-library-lead', password: randomUUID() + randomUUID(),
    role: 'admin', allowedModules: ['acg', 'dtco', 'benchmark', 'digital', 'ppa'], maxConcurrentJobs: 2,
  });

  const catalogRef = admission?.catalog ?? { path: `${V5}/experimental-catalog.json`, sha256: await sha(`${V5}/experimental-catalog.json`) };
  const recipeRef = admission?.recipe ?? { path: `${V5}/recipe.json`, sha256: await sha(`${V5}/recipe.json`) };
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_PATH = catalogRef.path;
  process.env.EDA_ACG_EXPERIMENTAL_CATALOG_SHA256 = catalogRef.sha256;
  process.env.EDA_ACG_EXPERIMENTAL_OWNER_IDS = owner.id;

  const catalog = await loadAcgExperimentalCatalog(catalogRef, '/usr/bin/podman');
  const entry = catalog.cells.get(CELL);
  if (!entry) throw new Error('catalog lacks ' + CELL);
  const cfg = entry.config || entry.retainedLayout;
  if (!cfg) throw new Error('catalog entry lacks a bound configuration');
  const recipe = JSON.parse((await verifiedFile(recipeRef)).toString('utf8'));
  const recipeCoordinate=admitted?.coordinate ?? coordinate ?? (admitted ? 'h'+admitted.variables.cell_height_tracks+'-v095':'h9-v095');
  const point = recipe.groups?.find((group) => group.id === (admitted?.groupId ?? 'ibex-core-required'))?.points?.[recipeCoordinate];
  if (!point) throw new Error('Recipe lacks requested point');
  const prototype = JSON.parse((await verifiedFile(recipe.prototype)).toString('utf8'));
  const referenceLiberty = prototype.qualification.reference.liberty;
  await verifiedFile(referenceLiberty);
  if (!point.settings?.assembly || !point.settings?.nativeProfiles) throw new Error('recipe point lacks assembly/native profiles');

  // Real singleton v3 requirement for the tie cell (same shape as the v5 required-masters file).
  if (coordinate || admission) {
    const manifest = JSON.parse((await verifiedFile(point.manifest)).toString('utf8'));
    if (manifest.height !== Number(recipeCoordinate[1])) throw new Error('Recipe manifest height differs from coordinate');
  }
  const manifestOverride = coordinate || admission ? point.manifest.path : process.env.M02_LIBRARY_MANIFEST || null;
  const requirement = manifestOverride ? null : {
    height: 9,
    items: CELLS.map((name) => ({ id: name, function: CELL_IDS[name].fn, catalogEntry: CELL_IDS[name].id, sourceOfficialMaster: CELL_IDS[name].off })),
    schemaVersion: 'acg.research-library-requirements.v3',
    unsupported: [],
  };
  const manifestPath = manifestOverride || path.join(privateDir, 'required-masters.json');
  if (!manifestOverride) await fs.writeFile(manifestPath, JSON.stringify(requirement, null, 2) + '\n', { mode: 0o600 });
  const manifestRef = await ref(manifestPath);

  const library = new LibraryPreparation(repos, storage);
  const settings = {
    ...point.settings,
    scale: coordinate ? (coordinate.endsWith('v095') ? 0.95 : 1.05) : 1, pinAccessCount: 1, pinOffsetPhase: 0, arrangement: 'fold',
    referenceLiberty,
  };
  if(admission){
    const v=admitted.variables;
    Object.assign(settings,{scale:v.vth0Scale,pinAccessCount:v.pin_access_count,pinOffsetPhase:v.pin_offset_phase,arrangement:v.tx_arrangement});
    if (reader) reader.exec('BEGIN');
    const current=library.get(owner.id,admitted.id);
    const vector=admitted.coordinate ?? JSON.stringify([v.cell_height_tracks,v.vth0Scale,v.pin_access_count,v.pin_offset_phase,v.tx_arrangement]);
    const key='acg-lib-'+createHash('sha256').update([admitted.groupId,vector,recipeRef.sha256,catalogRef.sha256].join('\0')).digest('hex').slice(0,56);
    if(admission.repeatId!==admitted.id || current?.items.length!==8 || current.preparation.catalog_sha256!==catalogRef.sha256 ||
       current.preparation.request_key!==key || current.preparation.manifest_sha256!==manifestRef.sha256 || !isDeepStrictEqual(admitted.manifest,manifestRef) ||
       !isDeepStrictEqual(JSON.parse(current.preparation.settings_json),settings))throw new Error('Stored queue differs from the admitted library');
    if(reader){
      const stages = preparationProgressQuery(repos.database.sqlite).all(owner.id, admitted.id);
      const selectedLibraries = [];
      const requirements = JSON.parse((await verifiedFile(manifestRef)).toString('utf8'));
      const completed = current.items.filter(item => item.status === 'complete');
      const official = completed.length ? await candidateLibertyProjection(referenceLiberty) : null;
      for (const item of completed) {
        const required = requirements.items.find(entry => entry.id === item.master);
        if (!required) throw new Error('Completed library item absent from manifest: '+item.master);
        const selection = await resolveCandidateWorkflowInputs(repos, storage, owner.id, [item.workflow_id], settings.nativeProfiles);
        const [cell] = selection.cells;
        if (selection.cells.length !== 1 || cell.masterName !== item.actual_master) {
          throw new Error('Completed library item differs from its workflow: '+item.master);
        }
        const [proof] = await matchLibraryRequirements({...requirements, items:[required]},
          [{requirementId:item.master, catalogEntry:required.catalogEntry, cell}], official.cells);
        if (!isDeepStrictEqual(proof, JSON.parse(item.binding_json))) {
          throw new Error('Stored library binding differs from verified requirement: '+item.master);
        }
        selectedLibraries.push(proof);
      }
      console.log(JSON.stringify({id:admitted.id,items:current.items.length,status:current.preparation.status,variables:v,
        cells:summarizePreparation(stages),stages,selectedLibraries}));
      reader.close();
      return;
    }
    if(current.preparation.status==='blocked' && retryAdmitted){
      const assemblyOnly=current.items.every(item=>item.status==='complete');
      if(!assemblyOnly && current.preparation.retry_used)throw new Error('The admitted preparation already used its retry');
      const receiptPath=path.join(OUT,'receipt.json');
      const archived=path.join(OUT,'blocked-'+admitted.id+(assemblyOnly?'-assembly-'+await sha(receiptPath):'')+'.json');
      try {await fs.link(receiptPath,archived);} catch(error){if(error.code!=='EEXIST')throw error;}
      const previous=JSON.parse(await fs.readFile(archived,'utf8'));
      if(previous.preparation?.id!==admitted.id || previous.preparation.status!=='blocked' ||
         previous.databasePath!==admission.queue.databasePath || !isDeepStrictEqual(previous.admission,await ref(admissionPath)) ||
         !isDeepStrictEqual(previous.catalog,catalogRef) || !isDeepStrictEqual(previous.recipe,recipeRef) ||
         !isDeepStrictEqual(previous.preparationManifest,manifestRef) || await sha(archived)!==await sha(receiptPath))
        throw new Error('Blocked receipt differs from admitted preparation');
      for(const item of current.items.filter(item=>item.issue==='Workflow artifacts unavailable or inconsistent')){
        try {
          const selected=await resolveCandidateWorkflowInputs(repos,storage,owner.id,[item.workflow_id],settings.nativeProfiles);
          const requirements=JSON.parse(current.preparation.manifest_json);
          const req=requirements.items.find(entry=>entry.id===item.master);
          const official=await candidateLibertyProjection(settings.referenceLiberty);
          await matchLibraryRequirements({...requirements,items:[req],unsupported:[]},
            [{requirementId:req.id,catalogEntry:req.catalogEntry,cell:selected.cells[0]}],official.cells);
        } catch(error){throw new Error(item.master+' still fails artifact validation: '+error.message);}
      }
      if(assemblyOnly){
        await resolveCandidateWorkflowInputs(repos,storage,owner.id,current.items.map(item=>item.workflow_id),settings.nativeProfiles,'research-library');
        library.retryAssembly(owner.id,admitted.id);
      }else library.retryStoppedPreparation(owner.id,admitted.id);
    }
  }
  const receiptSettings = { scale: settings.scale, pinAccessCount: settings.pinAccessCount, pinOffsetPhase: settings.pinOffsetPhase, arrangement: settings.arrangement, assembly: settings.assembly, nativeProfileKeys: Object.keys(settings.nativeProfiles) };
  const requestKey = checkpoint?.requestKey ?? 'real-library-' + randomUUID();
  let resumeKey=requestKey;
  if (durable) {
    const identity = {coordinate,work,owner:owner.id,requestKey,catalog:catalogRef,recipe:recipeRef,manifest:manifestRef};
    if (checkpoint && !isDeepStrictEqual(checkpoint,identity)) throw new Error('Stored coordinate queue uses different inputs');
    if (checkpoint) {
      if (reader) reader.exec('BEGIN');
      const jobs = repos.database.sqlite.prepare('SELECT id,owner_id,request_key FROM acg_library_preparations').all();
      const original=jobs.find(row=>row.request_key===requestKey);
      const retryKey=requestKey+'-retry';
      const retry=jobs.find(row=>row.request_key===retryKey);
      if(jobs.length && (!original || jobs.some(row=>row.owner_id!==owner.id || ![requestKey,retryKey].includes(row.request_key))))
        throw new Error('Checkpoint does not identify the existing preparation');
      if (reader) {
        const selected = retry ?? original;
        const current = selected && library.get(owner.id, selected.id);
        if (!current || current.preparation.catalog_sha256 !== catalogRef.sha256 ||
            current.preparation.manifest_sha256 !== manifestRef.sha256 ||
            !isDeepStrictEqual(JSON.parse(current.preparation.settings_json),settings) ||
            (retry && library.get(owner.id,original.id)?.preparation.status !== 'blocked')) {
          throw new Error('Coordinate queue differs from its recorded preparation');
        }
        const stages = preparationProgressQuery(reader).all(owner.id,selected.id);
        console.log(JSON.stringify({id:selected.id,items:current.items.length,status:current.preparation.status,coordinate,cells:summarizePreparation(stages),stages}));
        reader.close();
        return;
      }
      if(original && (retry || process.env.M02_RETRY_BLOCKED_COORDINATE==='1')){
        const prior=library.get(owner.id,original.id);
        if(prior?.preparation.status!=='blocked' || !preparationSettled(prior))
          throw new Error('A coordinate retry requires a terminal blocked preparation');
        const archive=path.join(OUT,'blocked-'+original.id+'.json');
        try {await fs.link(path.join(OUT,'receipt.json'),archive);} catch(error){if(error.code!=='EEXIST')throw error;}
        const receipt=JSON.parse(await fs.readFile(archive,'utf8'));
        if(receipt.preparation?.id!==original.id || receipt.preparation.status!=='blocked' ||
           receipt.databasePath!==path.join(work,'eda.sqlite') || !isDeepStrictEqual(receipt.catalog,catalogRef) ||
           !isDeepStrictEqual(receipt.settings,receiptSettings) || !isDeepStrictEqual(JSON.parse(prior.preparation.settings_json),settings) ||
           !isDeepStrictEqual(receipt.preparationManifest,manifestRef) || !isDeepStrictEqual(receipt.recipe,recipeRef))throw new Error('Blocked receipt differs from coordinate checkpoint');
        resumeKey=retryKey;
      }
    }
    if (!checkpoint) {
      const pending=checkpointPath+'.'+randomUUID();
      await fs.writeFile(pending,JSON.stringify(identity,null,2)+'\n',{flag:'wx',mode:0o600});
      try { await fs.link(pending,checkpointPath); } finally { await fs.unlink(pending); }
    }
  }
  const preparationId = admitted?.id ?? await library.create(owner.id, resumeKey, manifestRef, catalog, settings);
  const tools = [
    toolRow('acg-cellgen-host', 'acg-cellgen', '/usr/bin/python3'),
    toolRow('acg-cellgen-podman', 'acg-cellgen', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-model-python', 'acg-model-variant', '/usr/bin/python3'),
    toolRow('acg-lef-podman', 'acg-lef-writer', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pv-podman', 'acg-pv', '/usr/bin/podman', { XDG_RUNTIME_DIR: cfg.containerStorage.xdgRuntimeDir }),
    toolRow('acg-pex-python', 'acg-char-bridge', cfg.charRuntime.pexInterpreter, {}, 1800),
    // One bridge invocation runs the independent table and all direct edges serially.
    toolRow('acg-char-python', 'acg-char-bridge', cfg.charRuntime.charInterpreter, {}, 3600),
  ];
  for (const definition of tools) {
    const saved = repos.tools.save(definition);
    repos.tools.addHealth({
      id: randomUUID(), toolConfigurationId: saved.id, status: 'healthy', version: 'real-environment',
      checkedAt: new Date().toISOString(), durationMs: 1,
      message: 'Real interpreter/executable used by the platform library-preparation run harness.',
      missingDependencies: [], selfTestPassed: true,
    });
  }

  const bootstrap = await createExperimentalAcgBootstrap(repos, storage);
  if (!bootstrap) throw new Error('experimental bootstrap unavailable');
  const registry = createDefaultModuleRegistry([]);
  for (const adapter of bootstrap.adapters) registry.register(adapter);
  const { queueConcurrency: concurrency } = loadConfig({
    EDA_ACG_CHAR_CONCURRENCY: process.env.EDA_ACG_CHAR_CONCURRENCY ?? (admitted ? '2' : '1'),
  });
  const supervisor = new WorkerSupervisor(repos, registry, storage, concurrency, 10_000, 256 * 1024 * 1024, null, bootstrap.runtime, null, null);
  const coordinatorFailures = [];
  await supervisor.configureLibraryPreparation((ownsFence) => createLibraryPreparationCoordinator(repos, storage, ownsFence, failure => {
    console.error('Library preparation failed', failure);
    if (failure.preparationId === preparationId) coordinatorFailures.push(failure);
  }));
  const needsWorker = !preparationSettled(library.get(owner.id,preparationId));
  if (needsWorker) await supervisor.start();

  const started = Date.now();


  const workflowsRepo = new AcgWorkflowRepository(repos);
  const progressQuery = preparationProgressQuery(repos.database.sqlite);
  const idleLimitMs = (Math.max(...tools.map(tool => tool.timeoutSeconds)) + 120) * 1000;
  const { status, idleTimeout } = await waitForPreparation(() => {
    const current = library.get(owner.id, preparationId);
    const progress = progressQuery.all(owner.id, preparationId);
    return { status: String(current?.preparation.status ?? 'missing'), settled: current ? preparationSettled(current) : false, progress };
  }, idleLimitMs);
  const elapsedSeconds = (Date.now() - started) / 1000;
  const current = library.get(owner.id, preparationId);
  const views = library.view(owner.id, preparationId);
  const assembly = current?.preparation.assembly_json ? JSON.parse(String(current.preparation.assembly_json)) : null;
  const items = (current?.items ?? []).map((item) => {
    const workflow = typeof item.workflow_id === 'string' ? workflowsRepo.get(owner.id, item.workflow_id) : null;
    const childStages = typeof item.workflow_id === 'string' ? workflowsRepo.stages(owner.id, item.workflow_id).map((stage) => {
      const job = stage.job_id ? repos.jobs.get(String(stage.job_id)) : null;
      const error = job?.error ?? (stage.error_json ? JSON.parse(String(stage.error_json)) : null);
      return { kind: stage.kind, status: stage.status, jobId: stage.job_id ?? null,
        jobStatus: job?.status ?? null, errorCode: error?.code ?? null, errorMessage: error?.message ?? null };
    }) : [];
    return {
      master: item.master, function: item.function_name, status: item.status,
      actualMaster: item.actual_master ?? null, childWorkflowId: item.workflow_id ?? null,
      childWorkflowStatus: workflow?.status ?? null,
      childStages,
      binding: item.binding_json ? JSON.parse(String(item.binding_json)) : null,
      issue: item.issue ?? null,
    };
  });
  if (needsWorker) await supervisor.stop();

  // Diagnostics: when preparation fails to assemble, replay the same server-owned assembly call to
  // record the concrete failure reason instead of losing it behind the generic blocked state.
  let diagnostics = null;
  let itemDiagnostics = [];
  if (status !== 'constructed') {
    const workflowIds = (current?.items ?? []).map((item) => item.workflow_id).filter((value) => typeof value === 'string');
    for (const item of current?.items ?? []) {
      if (item.status !== 'failed' || typeof item.workflow_id !== 'string') continue;
      try {
        const selected = await resolveCandidateWorkflowInputs(repos, storage, owner.id, [item.workflow_id], settings.nativeProfiles);
        const requirements = manifestOverride ? JSON.parse(await fs.readFile(manifestOverride, 'utf8')) : requirement;
        const req = requirements.items.find((entry) => entry.id === item.master);
        if (!req) throw new Error('requirement entry missing');
        const official = await candidateLibertyProjection(settings.referenceLiberty);
        const matched = await matchLibraryRequirements({ ...requirements, items: [req], unsupported: [] }, [{ requirementId: req.id, catalogEntry: req.catalogEntry, cell: selected.cells[0] }], official.cells);
        itemDiagnostics.push({ master: item.master, status: 'matched', binding: matched[0] });
      } catch (error) {
        itemDiagnostics.push({ master: item.master, error: error instanceof Error ? error.message.slice(0, 800) : String(error) });
      }
    }
    try {
      const selection = await resolveCandidateWorkflowInputs(repos, storage, owner.id, workflowIds, settings.nativeProfiles, 'research-library');
      const summary = { workflowIds, cells: selection.cells.map((cell) => ({ masterName: cell.masterName, liberty: cell.liberty, lef: cell.lef, gds: cell.gds, pv: cell.pv, characterization: cell.characterization })) };
      try {
        const result = await assembleResearchLibrary({
          requiredMasters: selection.cells.map((cell) => cell.masterName).sort(),
          expectedSite: settings.assembly.expectedSite,
          outputParent: settings.assembly.outputParent,
          outputName: 'diagnostic-' + randomUUID(),
          gds: settings.assembly.gds,
          selection,
          ownsFence: () => true,
        });
        diagnostics = { resolved: summary, assembled: { status: result.status, manifest: result.manifest } };
      } catch (error) {
        diagnostics = { resolved: summary, assemblyError: error instanceof Error ? error.message.slice(0, 4000) : String(error) };
      }
    } catch (error) {
      diagnostics = { resolutionError: error instanceof Error ? error.message.slice(0, 600) : String(error) };
    }
    diagnostics.itemDiagnostics = itemDiagnostics;
    if (coordinatorFailures.length) diagnostics.coordinatorFailures = coordinatorFailures;
  }

  const receipt = {
    schemaVersion: 'acg.m02-real-library-preparation-evidence.v1',
    coordinate: admitted?.coordinate ?? coordinate ?? null,
    ...(admission ? {pointId:admission.point.pointId, variables:admitted.variables, admission:await ref(admissionPath)} : {}),
    scope: 'Real production library preparation using the recorded manifest: real DB/storage/user, real healthy tool rows, real experimental bootstrap, real WorkerSupervisor + library-preparation coordinator + ACG workflow coordinator, real cell workflow execution, real official-anchor requirement matching and real research-library assembly. No qualification, Ibex, PPA or scientific acceptance is claimed.',
    cell: CELL,
    expectation: EXPECT,
    catalog: catalogRef,
    recipe: recipeRef,
    preparationManifest: manifestRef,
    referenceLiberty,
    settings: receiptSettings,
    preparation: { id: preparationId, status, elapsedSeconds, view: views, items, assembly },
    databasePath: path.join(work, 'eda.sqlite'),
    storageRoot: path.join(work, 'storage'),
    diagnostics,
    ...(idleTimeout ? { observation: { reason: 'no-stage-progress', idleLimitMs } } : {}),
    createdAt: new Date().toISOString(),
  };
  const outPath = path.join(OUT, 'receipt.json');
  await publishM02Receipt(outPath, receipt);
  const shouldExport = process.env.M02_LIBRARY_EXPORT === undefined ? Boolean(coordinate || admission) : process.env.M02_LIBRARY_EXPORT === '1';
  if (shouldExport && status === 'constructed') {
    await exportLibrary(assembly, path.join(OUT, 'export'));
    if ((coordinate || admission) && items.length === 8) {
      const audit = fileURLToPath(new URL('./m02_archive_library_views.py', import.meta.url));
      const python = process.env.M02_LIBCHARX_PYTHON || path.join(homedir(), 'LibCharX/.venv/bin/python');
      execFileSync(python, [audit, OUT], { stdio: 'inherit' });
    }
  }
  // A fail-closed run is expected to end blocked with explicit per-item issues and no child workflow.
  const ok = EXPECT === 'blocked'
    ? status === 'blocked' && items.length > 0 && items.every((item) => ['unsupported', 'failed'].includes(item.status) && typeof item.issue === 'string' && item.issue.length > 0 && item.childWorkflowId === null)
    : status === 'constructed' && EXPECT === 'constructed';
  console.log(JSON.stringify({
    ok, status, elapsedSeconds,
    items: items.map((item) => ({ master: item.master, status: item.status, child: item.childWorkflowStatus, binding: item.binding?.masterName ?? null })),
    assembly: assembly ? { status: assembly.status, eligible: assembly.eligible, qualification: assembly.qualification, requiredMasters: assembly.requiredMasters, outputs: assembly.outputs, manifest: assembly.libraryManifest, gdsManifest: assembly.gdsManifest } : null,
  }, null, 2));
  console.log('receipt', outPath, await sha(outPath));
  const retryTimeout = !ok && admitted && EXPECT === 'constructed' && !retryAdmitted &&
    library.canRetryCharacterizationTimeout(owner.id, preparationId);
  database.close();
  if (admission || process.env.M02_LIBRARY_KEEP_WORK === '1') {
    console.log('kept work directory', work);
  } else {
    await makeWritable(work);
    await fs.rm(work, { recursive: true, force: true }).catch(() => {});
  }
  if (retryTimeout) {
    console.log('Recovering timed-out characterization under the original library admission', preparationId);
    return main(true);
  }
  if (!ok) {
    console.error(JSON.stringify({ receipt: outPath, ...preparationFailureDetails(receipt) }));
    process.exitCode = 1;
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
