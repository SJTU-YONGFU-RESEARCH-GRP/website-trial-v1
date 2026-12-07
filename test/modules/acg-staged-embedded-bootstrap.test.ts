import { beforeEach, expect, it, vi } from 'vitest';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { loadConfig } from '../../server/app/config.ts';
import { EdaDatabase } from '../../server/app/db/database.ts';

const mocks = vi.hoisted(() => ({ loader: vi.fn(), experimental: vi.fn(), library: vi.fn(), configure: vi.fn(), constructor: vi.fn(), start: vi.fn(async () => {}), stop: vi.fn(async () => {}) }));
vi.mock('../../server/modules/acgCellgen/stagedConfiguredBootstrap.ts', () => ({ createConfiguredStagedBootstrap: mocks.loader }));
vi.mock('../../server/modules/acgCellgen/experimentalBootstrap.ts', async importOriginal => ({
  ...await importOriginal<typeof import('../../server/modules/acgCellgen/experimentalBootstrap.ts')>(),
  createExperimentalAcgBootstrap: mocks.experimental,
}));
vi.mock('../../server/modules/acgCellgen/libraryPreparationCoordinator.ts', () => ({createLibraryPreparationCoordinator: mocks.library}));
vi.mock('../../server/worker/index.ts', () => ({ WorkerSupervisor: class {
  constructor(...args: unknown[]) { mocks.constructor(...args); }
  configureLibraryPreparation = mocks.configure;
  start = mocks.start;
  stop = mocks.stop;
} }));
const { createEdaApp } = await import('../../server/app/app.ts');
beforeEach(() => { vi.clearAllMocks(); mocks.loader.mockReset(); });

async function fixture() {
  const root = await mkdtemp(path.join(tmpdir(), 'staged-embedded-'));
  const config = loadConfig({ NODE_ENV: 'test', EDA_STORAGE_ROOT: root });
  const database = new EdaDatabase(config.databasePath);
  return { root, database, config };
}
it('does not load or validate staged configuration when embedded workers are disabled', async () => {
  const f = await fixture();
  mocks.loader.mockRejectedValue(new Error('operator configuration invalid'));
  const app = await createEdaApp({ config: f.config, database: f.database, scanRuntime: null, startWorkers: false, serveFrontend: false, logger: false });
  try { expect(mocks.loader).not.toHaveBeenCalled(); expect(mocks.constructor).not.toHaveBeenCalled(); }
  finally { await app.close(); await rm(f.root, { recursive: true, force: true }); }
});
it('passes configured dependencies to the embedded worker without enabling other runtimes', async () => {
  const f = await fixture();
  const dependencies = { runtime: vi.fn(), finalizer: vi.fn() };
  mocks.loader.mockResolvedValue(dependencies);
  const app = await createEdaApp({ config: f.config, database: f.database, scanRuntime: null, startWorkers: true, serveFrontend: false, logger: false });
  try {
    expect(mocks.loader).toHaveBeenCalledWith(app.eda.repositories, app.eda.storage);
    expect(mocks.constructor).toHaveBeenCalledTimes(1);
    expect(mocks.constructor.mock.calls[0].slice(6)).toEqual([null, null, null, dependencies]);
    expect(mocks.start).toHaveBeenCalledTimes(1);
  } finally { await app.close(); await rm(f.root, { recursive: true, force: true }); }
  expect(mocks.stop).toHaveBeenCalledTimes(1);
});
it('rejects an invalid explicit configuration before constructing an embedded worker', async () => {
  const f = await fixture(); mocks.loader.mockRejectedValue(new Error('operator configuration invalid'));
  try {
    await expect(createEdaApp({ config: f.config, database: f.database, scanRuntime: null, startWorkers: true, serveFrontend: false, logger: false })).rejects.toThrow('operator configuration invalid');
    expect(mocks.constructor).not.toHaveBeenCalled(); expect(mocks.start).not.toHaveBeenCalled();
  } finally { f.database.close(); await rm(f.root, { recursive: true, force: true }); }
});

it('connects the configured generation runtime and fences library dispatch before starting', async () => {
  const f = await fixture();
  vi.stubEnv('EDA_ACG_RESEARCH_LIBRARY_RECIPE_PATH', '/private/recipe.json');
  vi.stubEnv('EDA_ACG_RESEARCH_LIBRARY_RECIPE_SHA256', 'a'.repeat(64));
  const runtime = {prepare:vi.fn(), artifacts:vi.fn()};
  mocks.experimental.mockResolvedValue({adapters:[],runtime});
  try {
    const app = await createEdaApp({config:f.config, database:f.database, startWorkers:true, scanRuntime:null, logger:false});
    try {
      expect(mocks.constructor.mock.calls[0][7]).toBe(runtime);
      expect(mocks.configure).toHaveBeenCalledTimes(1);
      const ownsFence = () => false;
      await mocks.configure.mock.calls[0][0](ownsFence);
      expect(mocks.library).toHaveBeenCalledWith(app.eda.repositories, app.eda.storage, ownsFence);
      expect(mocks.configure.mock.invocationCallOrder[0]).toBeLessThan(mocks.start.mock.invocationCallOrder[0]);
    } finally { await app.close(); }
  } finally { vi.unstubAllEnvs(); await rm(f.root, {recursive:true,force:true}); }
});
