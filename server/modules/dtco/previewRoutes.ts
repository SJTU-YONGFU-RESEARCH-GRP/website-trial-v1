import { assertPairedArtifactAccess } from '../acgCellgen/pairedArtifactAccess.ts';
import fs from "node:fs/promises";
import { constants } from "node:fs";
import os from "node:os";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import type { FastifyInstance } from "fastify";
import type { ArtifactRecordV1 } from "../../../shared/contracts/v1.ts";
import type { Repositories } from "../../app/db/repositories.ts";
import type { StorageService } from "../../app/storage/storage.ts";
import { SafeProcessRunner } from "../../app/process/safeProcess.ts";
import { allowPublicRunner, assertOwnerOrAdmin } from "../../app/auth/guards.ts";
import { ApiError } from "../../app/api/errors.ts";
const rendererPath = fileURLToPath(new URL("../../../scripts/acg/render.py", import.meta.url));
const digest = (bytes: Buffer | string) => createHash("sha256").update(bytes).digest("hex");
const pngSignature = Buffer.from("89504e470d0a1a0a", "hex");
const invalid = () => new ApiError(422, "DTCO_PREVIEW_INVALID", "The retained GDS could not be rendered safely.");
/** Read one stable regular file using a fixed allocation, including an EOF probe. */
export async function readBoundedPreviewFile(filename: string, maxBytes: number, expectedSize?: number, sha256?: string): Promise<Buffer> {
  if (expectedSize !== undefined && (!Number.isSafeInteger(expectedSize) || expectedSize <= 0 || expectedSize > maxBytes)) throw invalid();
  const handle = await fs.open(filename, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const before = await handle.stat();
    if (!before.isFile() || !Number.isSafeInteger(before.size) || before.size <= 0 || before.size > maxBytes || expectedSize !== undefined && before.size !== expectedSize) throw invalid();
    const bytes = Buffer.alloc(before.size);
    let offset = 0;
    while (offset < bytes.length) {
      const { bytesRead } = await handle.read(bytes, offset, bytes.length - offset, offset);
      if (!bytesRead) throw invalid();
      offset += bytesRead;
    }
    const { bytesRead } = await handle.read(Buffer.alloc(1), 0, 1, offset);
    const after = await handle.stat();
    if (bytesRead || !after.isFile() || after.size !== before.size || after.mtimeMs !== before.mtimeMs || after.ctimeMs !== before.ctimeMs || sha256 !== undefined && digest(bytes) !== sha256) throw invalid();
    return bytes;
  } finally { await handle.close(); }
}
/** Per-app bounded memory cache. Never writes to retained job/result artifacts. */
export class DtcoGdsPreviewService {
  private readonly cache = new Map<string, Buffer>();
  private readonly pending = new Map<string, Promise<Buffer>>();
  private readonly abort = new AbortController();
  private tail: Promise<void> = Promise.resolve();
  constructor(private readonly repositories: Repositories, private readonly storage: StorageService, private readonly runner = new SafeProcessRunner(250)) {}
  async close(): Promise<void> { this.abort.abort(); await Promise.allSettled(this.pending.values()); this.cache.clear(); }
  async preview(artifact: ArtifactRecordV1): Promise<Buffer> {
    if (this.abort.signal.aborted) throw new ApiError(503, "DTCO_PREVIEW_UNAVAILABLE", "Preview service is closing.");
    let source: Buffer;
    try {
      const filename = await this.storage.resolveExisting(artifact.relativePath);
      source = await readBoundedPreviewFile(filename, (artifact.moduleId === "acg-paired-ibex" ? 32 : 16) * 1024 * 1024, artifact.sizeBytes, artifact.sha256);
    } catch { throw invalid(); }
    return this.previewVerifiedSource(source, artifact.sha256, artifact.moduleId === "acg-paired-ibex");
  }
  /** Trusted read models may supply already bounded/hash-verified bytes without inventing jobs/artifacts. */
  async previewVerifiedSource(source: Buffer, sourceSha256: string, chipOverview = false): Promise<Buffer> {
    if (this.abort.signal.aborted || !source.length || source.length > 32 * 1024 * 1024 || digest(source) !== sourceSha256) throw invalid();
    const tool = this.repositories.tools.active("acg").find(item => item.toolId === "acg-renderer");
    const health = tool && this.repositories.tools.latestHealth(tool.id);
    if (!tool?.interpreterPath || !tool.entryPoint || health?.status !== "healthy" || health.selfTestPassed !== true)
      throw new ApiError(503, "DTCO_PREVIEW_UNAVAILABLE", "The configured GDS preview renderer is unavailable.");
    let script: Buffer, interpreterHash: string;
    try {
      const entry = await fs.realpath(path.resolve(tool.rootPath ?? "", tool.entryPoint));
      if (entry !== await fs.realpath(rendererPath)) throw invalid();
      script = await fs.readFile(entry);
      interpreterHash = digest(await fs.readFile(await fs.realpath(tool.interpreterPath)));
    } catch { throw new ApiError(503, "DTCO_PREVIEW_UNAVAILABLE", "The trusted GDS preview renderer is unavailable."); }
    const key = digest(JSON.stringify([sourceSha256, chipOverview, digest(script), interpreterHash, tool.id, tool.revision]));
    const cached = this.cache.get(key);
    if (cached) return cached;
    const pending = this.pending.get(key);
    if (pending) return pending;
    if (this.pending.size >= 8) throw new ApiError(503, "DTCO_PREVIEW_BUSY", "The layout preview queue is full. Try again shortly.");
    const computation = this.tail.then(() => {
      if (this.abort.signal.aborted) throw new ApiError(503, "DTCO_PREVIEW_UNAVAILABLE", "Preview service is closing.");
      return this.render(source, script, tool, chipOverview);
    }).then(bytes => {
      if (this.cache.size >= 16) this.cache.delete(this.cache.keys().next().value!);
      this.cache.set(key, bytes); return bytes;
    });
    this.tail = computation.then(() => {}, () => {});
    this.pending.set(key, computation);
    try { return await computation; } finally { this.pending.delete(key); }
  }
  private async render(source: Buffer, script: Buffer, tool: NonNullable<ReturnType<Repositories["tools"]["get"]>>, chipOverview: boolean): Promise<Buffer> {
    const directory = await fs.mkdtemp(path.join(os.tmpdir(), "eda-dtco-preview-"));
    try {
      await fs.chmod(directory, 0o700);
      await fs.mkdir(path.join(directory, "input"), { mode: 0o700 });
      await fs.writeFile(path.join(directory, "input/layout.gds"), source, { mode: 0o600 });
      await fs.writeFile(path.join(directory, "render.py"), script, { mode: 0o600 });
      const result = await this.runner.run(directory, {
        tool: { ...tool, entryPoint: path.join(directory, "render.py"), environment: {}, environmentNames: [] },
        argv: ["--input", "input", "--output", "preview", ...(chipOverview ? ["--chip-overview"] : [])], cwd: directory, allowedCwdRoot: directory,
        timeoutSeconds: 20, maxOutputBytes: 1024 * 1024, abortSignal: this.abort.signal,
      });
      if (result.exitCode !== 0 || result.timedOut || result.outputLimitExceeded) throw invalid();
      // Reject a renderer-created output-directory symlink as well as leaf symlinks.
      if (await fs.realpath(path.join(directory, "preview")) !== path.join(directory, "preview")) throw invalid();
      const manifest = JSON.parse((await readBoundedPreviewFile(path.join(directory, "preview/manifest.json"), 64 * 1024)).toString("utf8"));
      const item = manifest.results?.[0];
      if (manifest.results?.length !== 1 || item?.status !== "available" || item.gdsPath !== "input/layout.gds" || item.previewPath !== "preview/layout.png" || item.sourceSha256 !== digest(source)) throw invalid();
      const bytes = await readBoundedPreviewFile(path.join(directory, "preview/layout.png"), 4 * 1024 * 1024);
      if (!bytes.subarray(0, 8).equals(pngSignature)) throw invalid();
      return bytes;
    } catch (error) { if (error instanceof ApiError) throw error; throw invalid(); }
    finally { await fs.rm(directory, { recursive: true, force: true }); }
  }
}
export function registerDtcoPreviewRoutes(app: FastifyInstance, repositories: Repositories, storage: StorageService): void {
  const service = new DtcoGdsPreviewService(repositories, storage);
  app.addHook("onClose", async () => service.close());
  app.get("/api/dtco/artifacts/:artifactId/preview", { preHandler: [allowPublicRunner(repositories)] }, async (request, reply) => {
    const artifact = repositories.artifacts.get(String((request.params as { artifactId: string }).artifactId));
    if (!artifact || !(artifact.moduleId === "dtco" || (artifact.moduleId === "acg-cellgen" || artifact.moduleId === "acg-paired-ibex") && artifact.role === "gds") || !artifact.relativePath.endsWith(".gds")) throw new ApiError(404, "NOT_FOUND", "DTCO GDS artifact not found.");
    const pairedSnapshot = artifact.moduleId === 'acg-paired-ibex' ? {...artifact} : null;
    if (pairedSnapshot) await assertPairedArtifactAccess(request, repositories, storage, pairedSnapshot);
    if (artifact.moduleId === "acg-cellgen") {
      assertOwnerOrAdmin(request, artifact.ownerId);
      const job = repositories.jobs.get(artifact.jobId);
      const result = artifact.resultId ? repositories.results.get("acg-cellgen", artifact.resultId, artifact.ownerId, false) : null;
      if (!job || job.moduleId !== "acg-cellgen" || job.ownerId !== artifact.ownerId || job.status !== "succeeded" || job.resultId !== artifact.resultId ||
          !result || result.moduleId !== "acg-cellgen" || result.ownerId !== artifact.ownerId || result.provenance.ownerId !== artifact.ownerId || result.provenance.origin !== "computed" || result.provenance.jobId !== job.id || result.provenance.parserId !== "acg-cellgen" || !result.artifactIds.includes(artifact.id))
        throw new ApiError(404, "NOT_FOUND", "Verified native generation artifact not found.");
    }
    // Native research artifacts remain owner-scoped even if a record is mislabelled published.
    if (artifact.moduleId === "acg-cellgen" || artifact.moduleId === "acg-paired-ibex" || artifact.visibility !== "published") {
      assertOwnerOrAdmin(request, artifact.ownerId);
      if (request.edaUser?.role === "admin" && request.edaUser.id !== artifact.ownerId) repositories.audit.write(request.edaUser.id, "artifact.admin_preview", "artifact", artifact.id, { ownerId: artifact.ownerId }, request.ip, request.headers["user-agent"] || null);
    }
    const bytes = await service.preview(artifact);
    if (pairedSnapshot) await assertPairedArtifactAccess(request, repositories, storage, pairedSnapshot);
    return reply.type("image/png").header("Cache-Control", "private, max-age=300").header("Content-Disposition", "inline; filename=layout.png").send(bytes);
  });
}
