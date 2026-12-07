import { createLibraryPreparationCoordinator } from '../modules/acgCellgen/libraryPreparationCoordinator.ts';
import { assertNoScheduledStartupWork } from './startupGuard.ts';
import { configuredSitePdnAdapter } from '../modules/acgCellgen/sitePdnBootstrap.ts';
import { createConfiguredStagedBootstrap } from '../modules/acgCellgen/stagedConfiguredBootstrap.ts';
import { createConfiguredPairedNativeBootstrap } from '../modules/acgCellgen/pairedNativeRuntime.ts';
import { createExperimentalAcgBootstrap } from "../modules/acgCellgen/experimentalBootstrap.ts";
import { createConfiguredAcgDiagnostic } from "../modules/acgCellgen/diagnosticBootstrap.ts";
import { createAcgCellgenAdapters } from "../modules/acgCellgen/adapters.ts";
import { loadConfig } from "../app/config.ts";
import { EdaDatabase } from "../app/db/database.ts";
import { makeRepositories } from "../app/db/repositories.ts";
import { createDefaultModuleRegistry } from "../app/modules/defaultRegistry.ts";
import { StorageService } from "../app/storage/storage.ts";
import { createConfiguredScanBootstrap } from "../modules/dtco/scanConfiguredBootstrap.ts";
import { WorkerSupervisor } from "./index.ts";

const config = loadConfig();
if (process.env.NODE_ENV === "production" && typeof process.getuid === "function" && process.getuid() === 0) throw new Error("the production EDA worker must not run as root");
const database = new EdaDatabase(config.databasePath); database.migrate(); const repositories = makeRepositories(database);
const storage = new StorageService(config.storageRoot); await storage.initialize();
const bootstrap = await createConfiguredScanBootstrap(repositories);
const acgBootstrap=await createExperimentalAcgBootstrap(repositories,storage) ?? await createConfiguredAcgDiagnostic(repositories,storage);
const pairedBootstrap=await createConfiguredPairedNativeBootstrap(repositories);
const stagedBootstrap=await createConfiguredStagedBootstrap(repositories,storage);
const sitePdnAdapter=await configuredSitePdnAdapter(repositories);
const registry = createDefaultModuleRegistry(bootstrap?.adapters ?? []); for (const adapter of acgBootstrap?.adapters ?? createAcgCellgenAdapters(repositories)) if (!registry.get(adapter.moduleId)) registry.register(adapter); if (pairedBootstrap) registry.register(pairedBootstrap.adapter); if (sitePdnAdapter) registry.register(sitePdnAdapter); const supervisor = new WorkerSupervisor(repositories, registry, storage, config.queueConcurrency, config.cancelGraceMs, config.maxLogBytes, bootstrap?.runtime ?? null, acgBootstrap?.runtime ?? null, pairedBootstrap?.runtime ?? null, stagedBootstrap); await supervisor.configureLibraryPreparation(ownsFence=>createLibraryPreparationCoordinator(repositories,storage,ownsFence)); await supervisor.start(process.env.EDA_WORKER_REQUIRE_IDLE === '1' ? () => assertNoScheduledStartupWork(database.sqlite) : undefined);
async function shutdown(): Promise<void> { await supervisor.stop(); database.close(); process.exit(0); }
process.once("SIGINT", () => void shutdown()); process.once("SIGTERM", () => void shutdown());
