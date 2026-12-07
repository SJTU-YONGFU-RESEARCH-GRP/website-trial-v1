import { createHash } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, readFile, realpath, stat } from 'node:fs/promises';
import path from 'node:path';
import {loadStagedSubmissionPlan} from './stagedSubmissionPlan.ts';
import {canonical as canonicalJson} from './pairedReports.ts';
import { prepareStagedWorkerDependencies, type StagedProductionConfig } from './stagedProductionFactory.ts';

const MAX_CONFIG_BYTES = 1024 * 1024;
const HASH = /^[a-f0-9]{64}$/;
type Ref = { path: string; sha256: string };
const obj = (x: unknown): x is Record<string, unknown> => !!x && typeof x === 'object' && !Array.isArray(x);
const exact = (x: Record<string, unknown>, keys: readonly string[]) => Object.keys(x).sort().join(',') === [...keys].sort().join(',');
function fail(m: string): never { throw new Error('Invalid configured staged worker: ' + m); }
const sha = (b: Buffer) => createHash('sha256').update(b).digest('hex');

async function canonical(p: unknown, label: string, directory = false): Promise<string> {
  if (typeof p !== 'string' || !path.isAbsolute(p) || path.normalize(p) !== p) fail(label + ' path');
  const st = await lstat(p).catch(() => null);
  if (!st || st.isSymbolicLink() || !(directory ? st.isDirectory() : st.isFile())) fail(label + ' file type');
  if (await realpath(p) !== p) fail(label + ' is not canonical');
  return p;
}
async function fileRef(x: unknown, label: string): Promise<Ref> {
  if (!obj(x) || !exact(x, ['path', 'sha256']) || typeof x.sha256 !== 'string' || !HASH.test(x.sha256)) fail(label + ' reference');
  const p = await canonical(x.path, label);
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(p)) hash.update(chunk);
  if (hash.digest('hex') !== x.sha256) fail(label + ' hash mismatch');
  return { path: p, sha256: x.sha256 };
}
async function closure(x: unknown, label: string): Promise<Ref[]> {
  if (!Array.isArray(x) || !x.length) fail(label + ' closure');
  const out: Ref[] = [];
  for (const [i, r] of x.entries()) out.push(await fileRef(r, label + '[' + i + ']'));
  if (new Set(out.map(r => r.path)).size !== out.length) fail(label + ' duplicate paths');
  return out;
}
async function metadataPin(x: unknown): Promise<StagedProductionConfig['metadata']> {
  if (!obj(x) || !exact(x, ['python','pythonSha256','cli','cliSha256','commandRoot','closure'])) fail('metadata keys');
  const python = await fileRef({ path: x.python, sha256: x.pythonSha256 }, 'metadata.python');
  const cli = await fileRef({ path: x.cli, sha256: x.cliSha256 }, 'metadata.cli');
  return { python: python.path, pythonSha256: python.sha256, cli: cli.path, cliSha256: cli.sha256,
    commandRoot: await canonical(x.commandRoot, 'metadata.commandRoot', true), closure: await closure(x.closure, 'metadata.closure') };
}
async function dispatchPin(x: unknown): Promise<StagedProductionConfig['dispatch']> {
  if (!obj(x) || !exact(x, ['python','supervisor','controller','launcher','closure','root'])) fail('dispatch keys');
  const refs = await closure(x.closure, 'dispatch.closure');
  if (!refs.some(r => r.path === '/usr/bin/taskset')) fail('dispatch taskset closure');
  return { python: await fileRef(x.python, 'dispatch.python'), supervisor: await fileRef(x.supervisor, 'dispatch.supervisor'),
    controller: await fileRef(x.controller, 'dispatch.controller'), launcher: await fileRef(x.launcher, 'dispatch.launcher'),
    closure: refs, root: await canonical(x.root, 'dispatch.root', true) };
}
const COMMON_REFS = ['sdc','rc','activity','case','technologyLef','commonGds','toolchain','tracks','floorplanFixture','physicalSupport'];
async function inputs(x: unknown): Promise<StagedProductionConfig['inputs']> {
  if (!obj(x) || !exact(x, ['common','branches']) || !obj(x.common) || !obj(x.branches)) fail('inputs');
  // Mirrors paired_stage_provenance_v1.validate_inputs; referenced manifest semantics
  // remain authoritative in the pinned metadata CLI, not a second JS implementation.
  if (!exact(x.common, [...COMMON_REFS, 'rtl','top']) || typeof x.common.top !== 'string' || !x.common.top.trim() ||
      !Array.isArray(x.common.rtl) || !x.common.rtl.length || !exact(x.branches, ['reference','treatment'])) fail('shared inputs or branches');
  const common: Record<string, unknown> = { top: x.common.top, rtl: [] };
  for (const r of x.common.rtl) {
    const ref = await fileRef(r, 'inputs.common.rtl');
    if (!['.v','.sv'].includes(path.extname(ref.path))) fail('RTL extension');
    (common.rtl as Ref[]).push(ref);
  }
  for (const k of COMMON_REFS) common[k] = await fileRef(x.common[k], 'inputs.common.' + k);
  if (path.extname((common.sdc as Ref).path) !== '.sdc' || path.extname((common.rc as Ref).path) !== '.tcl') fail('SDC/RC extension');
  const branches: Record<string, unknown> = {};
  for (const b of ['reference','treatment']) {
    const branch = x.branches[b];
    if (!obj(branch) || !exact(branch, ['liberty','lef'])) fail('branch keys');
    const liberty = await fileRef(branch.liberty, b + '.liberty'), lef = await fileRef(branch.lef, b + '.lef');
    if (path.extname(liberty.path) !== '.lib' || path.extname(lef.path) !== '.lef') fail('library extension');
    branches[b] = { liberty, lef };
  }
  return { common, branches };
}

/** Private operator configuration only. No environment means disabled; malformed opt-in fails startup. */
export async function createConfiguredStagedBootstrap(
  repositories: import('../../app/db/repositories.ts').Repositories,
  storage: import('../../app/storage/storage.ts').StorageService,
  env: NodeJS.ProcessEnv = process.env,
): Promise<import('../../worker/index.ts').StagedWorkerDependencies | null> {
  const configPath = env.EDA_ACG_STAGED_CONFIG_PATH, expected = env.EDA_ACG_STAGED_CONFIG_SHA256;
  if (configPath === undefined && expected === undefined) return null;
  if (typeof expected !== 'string' || !HASH.test(expected)) fail('configuration hash');
  const p = await canonical(configPath, 'configuration');
  if ((await stat(p)).size > MAX_CONFIG_BYTES) fail('configuration exceeds 1 MiB');
  const bytes = await readFile(p);
  if (bytes.length > MAX_CONFIG_BYTES || sha(bytes) !== expected) fail('configuration size/hash mismatch');
  const raw: unknown = JSON.parse(bytes.toString('utf8'));
  if (!obj(raw) || !['acg.staged-worker-config.v1','acg.staged-worker-config.v2','acg.staged-worker-config.v3'].includes(String(raw.schemaVersion)) || !exact(raw, ['schemaVersion','metadata','dispatch','runRoot','resourcePool',...(raw.schemaVersion==='acg.staged-worker-config.v3'?[]:['inputs']),...(raw.schemaVersion==='acg.staged-worker-config.v2'?['submissionPlan']:[])])) fail('schema or top-level keys');
  const config: StagedProductionConfig = { metadata: await metadataPin(raw.metadata), dispatch: await dispatchPin(raw.dispatch),
    runRoot: await canonical(raw.runRoot, 'runRoot', true), ...(raw.schemaVersion==='acg.staged-worker-config.v3'?{}:{inputs:await inputs(raw.inputs)}), resourcePool: await fileRef(raw.resourcePool, 'resourcePool') };
  if(raw.schemaVersion==='acg.staged-worker-config.v3'){await fileRef({path:p,sha256:expected},'configuration');return prepareStagedWorkerDependencies({...config,candidateBinding:{config:{path:p,sha256:expected}}},repositories,storage);}
  if(raw.schemaVersion==='acg.staged-worker-config.v2'){const plan=await fileRef(raw.submissionPlan,'submissionPlan');const parsed=await loadStagedSubmissionPlan(plan);if(canonicalJson(config.inputs)!==canonicalJson(parsed.inputs))fail('submission plan inputs');return prepareStagedWorkerDependencies({...config,submissionBinding:{plan,config:{path:p,sha256:expected}}},repositories,storage);}
  return prepareStagedWorkerDependencies(config, repositories, storage);
}
