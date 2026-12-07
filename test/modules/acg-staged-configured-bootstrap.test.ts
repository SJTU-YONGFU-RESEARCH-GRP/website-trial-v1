import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';

const prepare = vi.fn(async (config: unknown, _repositories: unknown, _storage: unknown) => ({ config }));
vi.mock('../../server/modules/acgCellgen/stagedProductionFactory.ts', () => ({ prepareStagedWorkerDependencies: prepare }));
const { createConfiguredStagedBootstrap } = await import('../../server/modules/acgCellgen/stagedConfiguredBootstrap.ts');
const hash = (b: Buffer) => createHash('sha256').update(b).digest('hex');
const env = (p: string, h: string) => ({ EDA_ACG_STAGED_CONFIG_PATH: p, EDA_ACG_STAGED_CONFIG_SHA256: h });

async function fixture() {
  const root = await mkdtemp(path.join(tmpdir(), 'acg-config-'));
  const put = async (name: string, value: string | Buffer) => { const p = path.join(root, name); const b = Buffer.from(value); await writeFile(p, b); return { path: p, sha256: hash(b) }; };
  const dir = async (name: string) => { const p = path.join(root, name); await (await import('node:fs/promises')).mkdir(p); return p; };
  const python = await put('python.py', '#!/bin/sh\n'), cli = await put('cli.py', '#!/bin/sh\n');
  const controller = await put('controller.py', 'controller'), supervisor = await put('supervisor.py', 'supervisor'), launcher = await put('launcher.py', 'launcher');
  const commandRoot = await dir('commands'), runRoot = await dir('runs');
  const pool = await put('pool.json', JSON.stringify({ schemaVersion: 'acg.fresh-stage-resource-pool.v1', allowedCPUs: [11], threadsPerNative: 1, externalOwners: [] }));
  const common: any = { top: 'top' };
  const names = ['sdc','rc','activity','case','technologyLef','commonGds','toolchain','tracks','floorplanFixture','physicalSupport'];
  for (const n of names) common[n] = await put(n + (n === 'sdc' ? '.sdc' : n === 'rc' ? '.tcl' : '.dat'), n);
  common.rtl = [await put('top.v', 'module top; endmodule')];
  const branch = async (n: string) => ({ liberty: await put(n + '.lib', 'library ' + n), lef: await put(n + '.lef', 'MACRO ' + n) });
  const cfgValue: any = { schemaVersion: 'acg.staged-worker-config.v1',
    metadata: { python: python.path, pythonSha256: python.sha256, cli: cli.path, cliSha256: cli.sha256, commandRoot, closure: [controller] },
    dispatch: { python, supervisor, controller, launcher, closure: [{ path: '/usr/bin/taskset', sha256: hash(await readFile('/usr/bin/taskset')) }], root: commandRoot },
    runRoot, inputs: { common, branches: { reference: await branch('reference'), treatment: await branch('treatment') } }, resourcePool: pool };
  const config = await put('config.json', JSON.stringify(cfgValue));
  return { root, cfgValue, config, put, dir };
}
describe('configured staged bootstrap', () => {
  beforeEach(() => prepare.mockClear());
  it('is disabled without env', async () => {
    const f = await fixture(); try { expect(await createConfiguredStagedBootstrap({} as never, {} as never, {})).toBeNull(); } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('validates exact schema and delegates once', async () => {
    const f = await fixture(); try {
      const result = await createConfiguredStagedBootstrap({ db: 1 } as never, { storage: 2 } as never, env(f.config.path, f.config.sha256));
      expect(result).toBeDefined(); expect(prepare).toHaveBeenCalledTimes(1);
      const { schemaVersion: _schema, ...expectedConfig } = f.cfgValue;
      expect(prepare).toHaveBeenCalledWith(expectedConfig, { db: 1 }, { storage: 2 });
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('loads v3 operator-only configuration and rejects candidate inputs in it', async () => {
    const f = await fixture(); try {
      const {inputs: _inputs, ...operator} = f.cfgValue;
      const value = {...operator, schemaVersion:'acg.staged-worker-config.v3'};
      const ref = await f.put('v3.json', JSON.stringify(value));
      await createConfiguredStagedBootstrap({} as never, {} as never, env(ref.path,ref.sha256));
      expect(prepare).toHaveBeenCalledWith(expect.objectContaining({candidateBinding:{config:ref}}), {}, {});
      const bad=await f.put('v3-bad.json',JSON.stringify({...value,inputs:_inputs}));
      await expect(createConfiguredStagedBootstrap({} as never,{} as never,env(bad.path,bad.sha256))).rejects.toThrow(/schema|top-level/);
    } finally {await rm(f.root,{recursive:true,force:true});}
  });
  it('rejects partial and malformed configuration hash', async () => {
    const f = await fixture(); try {
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, { EDA_ACG_STAGED_CONFIG_PATH: f.config.path })).rejects.toThrow(/hash/);
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(f.config.path, '0'.repeat(64)))).rejects.toThrow(/hash/);
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('rejects wrong schema and extra top-level keys', async () => {
    const f = await fixture(); try {
      for (const value of [{ ...f.cfgValue, schemaVersion: 'wrong' }, { ...f.cfgValue, extra: true }]) {
        const b = Buffer.from(JSON.stringify(value)), p = path.join(f.root, 'bad.json'); await writeFile(p, b);
        await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).rejects.toThrow(/schema|top-level/);
      }
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('rejects dispatch missing, extra, or invalid fields', async () => {
    const f = await fixture(); try {
      for (const dispatch of [{ ...f.cfgValue.dispatch, launcher: undefined }, { ...f.cfgValue.dispatch, extra: true }, { ...f.cfgValue.dispatch, closure: [] }]) {
        const value = { ...f.cfgValue, dispatch }, b = Buffer.from(JSON.stringify(value)), p = path.join(f.root, 'dispatch.json'); await writeFile(p, b);
        await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).rejects.toThrow(/dispatch/);
      }
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('rejects missing, unknown, or overridden branches', async () => {
    const f = await fixture(); try {
      for (const branches of [{ reference: f.cfgValue.inputs.branches.reference }, { ...f.cfgValue.inputs.branches, extra: {} }, { ...f.cfgValue.inputs.branches, reference: { liberty: f.cfgValue.inputs.branches.reference.liberty, lef: f.cfgValue.inputs.branches.reference.lef, override: true } }]) {
        const value = { ...f.cfgValue, inputs: { ...f.cfgValue.inputs, branches } }, b = Buffer.from(JSON.stringify(value)), p = path.join(f.root, 'branches.json'); await writeFile(p, b);
        await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).rejects.toThrow(/branch|shared/);
      }
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('rejects symlink config and non-directory runRoot', async () => {
    const f = await fixture(); try {
      const link = path.join(f.root, 'link.json'); await symlink(f.config.path, link);
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(link, f.config.sha256))).rejects.toThrow(/regular|canonical|type/);
      const value = { ...f.cfgValue, runRoot: f.cfgValue.inputs.common.sdc.path }, b = Buffer.from(JSON.stringify(value)), p = path.join(f.root, 'root.json'); await writeFile(p, b);
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).rejects.toThrow(/runRoot|type/);
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('rejects changed referenced artifact hash', async () => {
    const f = await fixture(); try {
      await writeFile(f.cfgValue.inputs.common.sdc.path, 'changed');
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(f.config.path, f.config.sha256))).rejects.toThrow(/hash/);
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('accepts referenced files larger than 1 MiB', async () => {
    const f = await fixture(); try {
      const large = await f.put('large.gds', Buffer.alloc(1024 * 1024 + 5, 7));
      f.cfgValue.inputs.common.commonGds = large; const b = Buffer.from(JSON.stringify(f.cfgValue)), p = path.join(f.root, 'large-config.json'); await writeFile(p, b);
      expect(await createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).toBeDefined();
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
  it('wires awaited loader as final WorkerSupervisor argument', async () => {
    const source = await readFile(new URL('../../server/worker/main.ts', import.meta.url), 'utf8');
    expect(source).toMatch(/await createConfiguredStagedBootstrap\(repositories,storage\)/);
    expect(source).toMatch(/new WorkerSupervisor\([\s\S]*stagedBootstrap\)/);
  });
  it('rejects configuration documents over 1 MiB', async () => {
    const f = await fixture(); try {
      const value = { ...f.cfgValue, padding: 'x'.repeat(1024 * 1024) }, b = Buffer.from(JSON.stringify(value)), p = path.join(f.root, 'oversize.json'); await writeFile(p, b);
      await expect(createConfiguredStagedBootstrap({} as never, {} as never, env(p, hash(b)))).rejects.toThrow(/1 MiB|size/);
    } finally { await rm(f.root, { recursive: true, force: true }); }
  });
});
