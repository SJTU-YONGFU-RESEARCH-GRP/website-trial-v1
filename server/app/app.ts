import { createExperimentalAcgBootstrap } from '../modules/acgCellgen/experimentalBootstrap.ts';
import { createLibraryPreparationCoordinator } from '../modules/acgCellgen/libraryPreparationCoordinator.ts';
import { researchLibraryRecipeRef } from '../modules/acgCellgen/researchLibraryRecipe.ts';
import { createConfiguredStagedBootstrap } from '../modules/acgCellgen/stagedConfiguredBootstrap.ts';
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import Fastify, { type FastifyInstance } from "fastify";
import cookie from "@fastify/cookie";
import multipart from "@fastify/multipart";
import swagger from "@fastify/swagger";
import swaggerUi from "@fastify/swagger-ui";
import staticFiles from "@fastify/static";
import { API_SCHEMA_VERSION, MODULE_IDS, SCAN_MODULE_IDS } from "../../shared/contracts/v1.ts";
import { loadConfig, type ServerConfig } from "./config.ts";
import { EdaDatabase } from "./db/database.ts";
import { makeRepositories } from "./db/repositories.ts";
import { ModuleRegistry } from "./modules/registry.ts";
import { StorageService } from "./storage/storage.ts";
import { installAuthResolution } from "./auth/guards.ts";
import { SafeProcessRunner } from "./process/safeProcess.ts";
import { ToolHealthService } from "./tools/health.ts";
import type { PairedIbexRuntime } from "../modules/acgCellgen/pairedCoordinator.ts";
import type { ScanRuntime } from "../modules/dtco/scanCoordinator.ts";
import { createConfiguredScanBootstrap } from "../modules/dtco/scanConfiguredBootstrap.ts";
import { WorkerSupervisor } from "../worker/index.ts";
import { ApiError } from "./api/errors.ts";
import { registerAuthRoutes } from "./api/authRoutes.ts";
import { registerModuleRoutes } from "./api/moduleRoutes.ts";
import { registerJobRoutes } from "./api/jobRoutes.ts";
import { registerResultRoutes } from "./api/resultRoutes.ts";
import { registerAdminRoutes } from "./api/adminRoutes.ts";
import { success } from "./api/http.ts";
import { registerDtcoScanRoutes } from "../modules/dtco/scanRoutes.ts";
import { createAcgCellgenAdapters } from "../modules/acgCellgen/adapters.ts";
import { registerAcgCellgenRoutes } from "../modules/acgCellgen/routes.ts";
import { registerDtcoRoutes } from "../modules/dtco/routes.ts";
import { configureDtcoPipeline } from "../modules/dtco/pipeline.ts";
import { registerDtcoSelectionRoutes } from "../modules/dtco/selectionRoutes.ts";
import { registerDtcoOptimizationRoutes } from "../modules/dtco/optimizationRoutes.ts";
import { registerBenchmarkExplorerRoutes } from "../modules/benchmark/explorerRoutes.ts";

export interface EdaAppOptions { config?: ServerConfig; registry?: ModuleRegistry; database?: EdaDatabase; startWorkers?: boolean; serveFrontend?: boolean; logger?: boolean; scanRuntime?: ScanRuntime | null; pairedRuntime?: PairedIbexRuntime | null; }

export async function createEdaApp(options: EdaAppOptions = {}): Promise<FastifyInstance> {
  const bootLog = (message: string): void => { if (process.env.EDA_DEBUG_BOOT === "1") process.stderr.write(`[eda-boot] ${message}\n`); };
  const config = options.config || loadConfig();
  if (process.env.NODE_ENV === "production" && typeof process.getuid === "function" && process.getuid() === 0) throw new Error("the production EDA backend must not run as root");
  const app = Fastify({ logger: options.logger ?? true, trustProxy: config.trustProxy, requestIdHeader: "x-request-id", genReqId: () => randomUUID(), bodyLimit: 1_048_576 });
  bootLog("fastify created");
  const database = options.database || new EdaDatabase(config.databasePath); database.migrate();
  bootLog("database migrated");
  const repositories = makeRepositories(database); const storage = new StorageService(config.storageRoot); await storage.initialize();
  bootLog("storage initialized");
  const registry = options.registry || new ModuleRegistry(); const runner = new SafeProcessRunner(config.cancelGraceMs);
  const bootstrap = options.scanRuntime === undefined && SCAN_MODULE_IDS.every(id => !registry.get(id)) ? await createConfiguredScanBootstrap(repositories) : null;
  if (bootstrap) for (const adapter of bootstrap.adapters) registry.register(adapter);
  const libraryRuntime = options.startWorkers && researchLibraryRecipeRef()
    ? await createExperimentalAcgBootstrap(repositories, storage) : null;
  for (const adapter of libraryRuntime?.adapters ?? createAcgCellgenAdapters(repositories)) if (!registry.get(adapter.moduleId)) registry.register(adapter);
  const scanRuntime = options.scanRuntime === undefined ? bootstrap?.runtime ?? null : options.scanRuntime;
  configureDtcoPipeline(repositories, registry);
  const probeRoot = storage.resolve("work-probes"); await fs.promises.mkdir(probeRoot, { recursive: true, mode: 0o750 });
  const health = new ToolHealthService(repositories.tools, runner, probeRoot);
  const stagedBootstrap = options.startWorkers ? await createConfiguredStagedBootstrap(repositories, storage) : null;
  const workers = options.startWorkers ? new WorkerSupervisor(repositories, registry, storage, config.queueConcurrency, config.cancelGraceMs, config.maxLogBytes, scanRuntime, libraryRuntime?.runtime ?? null, options.pairedRuntime ?? null, stagedBootstrap) : null;

  if (workers && libraryRuntime) {
    await workers.configureLibraryPreparation(ownsFence => createLibraryPreparationCoordinator(repositories, storage, ownsFence));
  }

  app.decorate("eda", { config, database, repositories, storage, registry, workers });
  app.decorateRequest("edaUser", null); app.decorateRequest("edaSessionId", null); app.decorateRequest("edaCsrfHash", null);
  await app.register(cookie);
  bootLog("cookie registered");
  await app.register(multipart, { limits: { files: config.upload.maxFiles, fileSize: config.upload.maxFileBytes, fieldNameSize: 2048, fields: 32, parts: config.upload.maxFiles + 32 }, throwFileSizeLimit: true });
  bootLog("multipart registered");
  await app.register(swagger, { openapi: { info: { title: "EDA Compute Platform API", version: "1.0.0", description: "Persistent Benchmark, Digital, PPA and ACG computation API" }, tags: ["auth", "modules", "drafts", "jobs", "artifacts", "results", "admin"].map((name) => ({ name })) } });
  bootLog("swagger registered");
  await app.register(swaggerUi, { routePrefix: "/api/docs" });
  bootLog("swagger UI registered");
  app.addHook("onRequest", installAuthResolution(repositories, config.cookieName));
  app.addHook("onRequest", async (request) => {
    if (!["POST", "PUT", "PATCH", "DELETE"].includes(request.method) || !config.publicOrigin) return;
    const origin = request.headers.origin;
    if (origin && origin !== config.publicOrigin) throw new ApiError(403, "ORIGIN_INVALID", "cross-origin state changes are not permitted");
  });
  app.addHook("onSend", async (_request, reply, payload) => {
    reply.header("X-Content-Type-Options", "nosniff")
      .header("Referrer-Policy", "same-origin")
      .header("X-Frame-Options", "DENY")
      .header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'");
    return payload;
  });
  app.setErrorHandler((error, request, reply) => {
    const normalized = error instanceof Error ? error : new Error(String(error));
    const apiError = normalized instanceof ApiError ? normalized : null; const status = apiError?.statusCode || ("statusCode" in normalized && typeof normalized.statusCode === "number" ? normalized.statusCode : 500);
    if (status >= 500) request.log.error(error);
    reply.status(status).send({ schemaVersion: API_SCHEMA_VERSION, error: { code: apiError?.code || (status === 500 ? "INTERNAL_ERROR" : "REQUEST_INVALID"), message: status === 500 ? "internal server error" : normalized.message, details: apiError?.details || null, requestId: request.id } });
  });

  app.get("/api/health", { schema: { tags: ["modules"] } }, async () => success({ status: "healthy", database: "sqlite", queues: MODULE_IDS }));
  registerAuthRoutes(app, repositories, config); registerModuleRoutes(app, repositories, registry, storage, config); registerJobRoutes(app, repositories, storage, workers); registerResultRoutes(app, repositories, storage); registerAdminRoutes(app, repositories, health, storage, workers);

  registerBenchmarkExplorerRoutes(app, repositories, storage);
  registerDtcoRoutes(app, repositories, storage);
  registerDtcoScanRoutes(app, repositories, registry, workers ?? undefined);
  registerAcgCellgenRoutes(app, repositories, storage);
  registerDtcoOptimizationRoutes(app, repositories, storage);
  registerDtcoSelectionRoutes(app, repositories, storage);

  const frontendRoot = path.resolve(process.cwd(), "dist");
  if (options.serveFrontend !== false && fs.existsSync(frontendRoot)) {
    bootLog("registering frontend");
    // Register a wildcard static route instead of eagerly materializing one
    // Fastify route per retained EDA artifact. The production bundle can be
    // several gigabytes even with only a few hundred files.
    await app.register(staticFiles, { root: frontendRoot, wildcard: true });
    bootLog("frontend registered");
    app.setNotFoundHandler(async (request, reply) => { if (request.method === "GET" && !request.url.startsWith("/api/")) return reply.type("text/html").sendFile("index.html"); return reply.status(404).send({ schemaVersion: API_SCHEMA_VERSION, error: { code: "NOT_FOUND", message: "route not found", details: null, requestId: request.id } }); });
  }
  app.addHook("onClose", async () => { await workers?.stop(); database.close(); }); if(workers) await workers.start();
  bootLog("app ready for listen");
  return app;
}

declare module "fastify" {
  interface FastifyInstance {
    eda: {
      config: ServerConfig; database: EdaDatabase; repositories: ReturnType<typeof makeRepositories>;
      storage: StorageService; registry: ModuleRegistry; workers: WorkerSupervisor | null;
    };
  }
}
