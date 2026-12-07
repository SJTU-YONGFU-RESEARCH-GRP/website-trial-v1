import type { FastifyInstance, FastifyRequest } from "fastify";
import type { Repositories } from "../../app/db/repositories.ts";
import type { ModuleRegistry } from "../../app/modules/registry.ts";
import { SCAN_MODULE_IDS } from "../../../shared/contracts/v1.ts";
import { validateDtcoScan } from "../../../shared/contracts/dtcoScan.ts";
import { allowPublicRunner, csrfGuardOrPublicRunner } from "../../app/auth/guards.ts";
import { ApiError } from "../../app/api/errors.ts";
import { success } from "../../app/api/http.ts";
import { loadScanLock, type LoadedScanLock } from "./scanLock.ts";
import { ScanRepository } from "./scanRepository.ts";
import { buildScanReadModel } from "./scanReadModel.ts";

/** Set only when a durable coordinator is installed, never merely on tool discovery. */
export interface ScanAdmission { ready(lockDigest?: string): boolean; coversGeometry?(widthsUm: number[], lengthsUm: number[]): boolean }
export function registerDtcoScanRoutes(app: FastifyInstance, repositories: Repositories, registry: ModuleRegistry, admission?: ScanAdmission): void {
  const scans = new ScanRepository(repositories.database);
  const read = [allowPublicRunner(repositories), async (request: FastifyRequest) => {
    if (!request.edaUser!.allowedModules.includes("dtco") && request.edaUser!.role !== "admin") throw new ApiError(403, "MODULE_FORBIDDEN", "DTCO access is required");
  }];
  const availability = (loaded: LoadedScanLock | null): string | null => {
    if (!loaded) return "Authoritative scan lock is missing or its files could not be verified. Configure EDA_DTCO_SCAN_LOCK.";
    const missing = SCAN_MODULE_IDS.filter(id => !registry.get(id));
    if (missing.length) return `Native scan adapters unavailable: ${missing.join(", ")}`;
    if (!admission?.ready(loaded.digest)) return "Scan execution coordinator is not configured or the lock or tool health changed.";
    return null;
  };
  app.get("/api/dtco/scan/options", { preHandler: read }, async () => {
    const loaded = await loadScanLock();
    const reason = availability(loaded.available ? loaded.value : null);
    return success({ available: reason === null, reason, lock: loaded.available ? loaded.lock : null, lockDigest: loaded.available ? loaded.value.digest : null });
  });
  app.get("/api/dtco/scans", { preHandler: read }, async request => {
    const rows = scans.list(request.edaUser!.id);
    return success(rows.map(row => ({ id: String(row.id), status: String(row.status), createdAt: String(row.created_at) })));
  });
  app.get("/api/dtco/scans/:id", { preHandler: read }, async request => {
    const id = String((request.params as { id: string }).id);
    try { return success(buildScanReadModel(repositories, id, request.edaUser!.id, request.edaUser!.role === "admin")); }
    catch (error) {
      if (error instanceof Error && error.message === "Scan not found") throw new ApiError(404, "NOT_FOUND", "Scan not found");
      throw error;
    }
  });
  app.post("/api/dtco/scans/:id/cancel", { preHandler: [...read, csrfGuardOrPublicRunner(repositories)] }, async request => {
    const id = String((request.params as { id: string }).id);
    const batch = scans.get(id);
    if (!batch || batch.owner_id !== request.edaUser!.id && request.edaUser!.role !== "admin") throw new ApiError(404, "NOT_FOUND", "Scan not found");
    if (!["queued", "running"].includes(String(batch.status))) throw new ApiError(409, "SCAN_NOT_CANCELLABLE", "Only an active scan can be cancelled");
    scans.cancel(id);
    repositories.audit.write(request.edaUser!.id, "dtco.scan.cancel", "dtco-scan", id);
    return success({ id, status: "cancelled" });
  });
  app.post("/api/dtco/scans", { preHandler: [...read, csrfGuardOrPublicRunner(repositories)] }, async (request, reply) => {
    const body = request.body as { request?: unknown; lockDigest?: unknown; submissionKey?: unknown } | null;
    if (!body || typeof body !== "object" || Array.isArray(body) || Object.keys(body).some(key => !["request", "lockDigest", "submissionKey"].includes(key)) || typeof body.submissionKey !== "string" || !/^[a-zA-Z0-9_-]{16,128}$/.test(body.submissionKey)) throw new ApiError(400, "4001", "Invalid scan submission envelope");
    const loaded = await loadScanLock();
    if (!loaded.available) throw new ApiError(409, "SCAN_UNAVAILABLE", availability(null)!);
    const validated = validateDtcoScan(loaded.lock, body.request);
    if (!validated.ok) throw new ApiError(400, "4001", "Invalid W/L scan", { issues: validated.error.issues });
    if (body.lockDigest !== loaded.value.digest) throw new ApiError(409, "SCAN_LOCK_CHANGED", "Reload scan configuration before submitting");
    const reason = availability(loaded.value);
    if (reason) throw new ApiError(409, "SCAN_UNAVAILABLE", reason);
    if (admission?.coversGeometry && !admission.coversGeometry(validated.value.widthsUm,validated.value.lengthsUm)) throw new ApiError(409, "SCAN_LAYOUT_UNAVAILABLE", "The requested geometry has no matching locked physical layout.");
    const inputHashes: Record<string, string> = { executionManifest: loaded.value.digest };
    loaded.value.assets.forEach((asset, i) => { inputHashes[`asset:${i}:${asset.role}`] = asset.sha256; });
    loaded.value.tools.forEach(tool => { inputHashes[`tool:${tool.name}`] = tool.sha256; });
    const reserved = scans.reserve(request.edaUser!.id, body.submissionKey, loaded.lock, body.request, inputHashes);
    reply.code(201);
    return success({ id: reserved.id });
  });
}
