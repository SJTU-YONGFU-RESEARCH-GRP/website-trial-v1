import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createHash, randomUUID } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DtcoGdsPreviewService, readBoundedPreviewFile } from "../../server/modules/dtco/previewRoutes.ts";
import { createEdaApp } from "../../server/app/app.ts";
import { loadConfig } from "../../server/app/config.ts";
import { SafeProcessRunner } from "../../server/app/process/safeProcess.ts";
const roots: string[] = [];
const sha = (b: Buffer | string) => createHash("sha256").update(b).digest("hex");
const png = Buffer.concat([Buffer.from("89504e470d0a1a0a", "hex"), Buffer.from("test-image")]);
afterEach(async () => { vi.restoreAllMocks(); await Promise.all(roots.splice(0).map(root => fs.rm(root, { recursive: true, force: true }))); });
async function setup(native = false) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), "dtco-preview-test-")); roots.push(root);
  const app = await createEdaApp({ config: loadConfig({ EDA_STORAGE_ROOT: root }), startWorkers: false, serveFrontend: false, logger: false });
  const repos = app.eda.repositories;
  const owner = repos.users.create({ username: "preview-owner", password: "strong-password" });
  const other = repos.users.create({ username: "preview-other", password: "strong-password" });
  const session = repos.sessions.create(owner.id, 1), otherSession = repos.sessions.create(other.id, 1);
  const tool = repos.tools.save({ toolId: "acg-renderer", moduleId: "acg", adapterId: "acg", adapterVersion: "1", enabled: true, executablePath: null, interpreterPath: process.execPath, rootPath: process.cwd(), entryPoint: "scripts/acg/render.py", workingDirectory: null, timeoutSeconds: 30, maxConcurrency: 1, environment: {}, environmentNames: [], versionProbeArgv: [] });
  repos.tools.addHealth({ id: randomUUID(), toolConfigurationId: tool.id, status: "healthy", version: "1", checkedAt: new Date().toISOString(), durationMs: 1, message: "test", missingDependencies: [], selfTestPassed: true });
  const manifest: any = { schemaVersion: "eda.input-manifest.v1", files: [], totalBytes: 0, fileCount: 0, rootHint: null, createdAt: new Date().toISOString() };
  const job = repos.jobs.createDraft(owner.id, native ? "acg-cellgen" : "dtco", "run", "test", manifest);
  const source = Buffer.from("GDS-test-source"), relative = "jobs/" + job.id + "/layout.gds";
  await fs.mkdir(path.dirname(app.eda.storage.resolve(relative)), { recursive: true });
  await fs.writeFile(app.eda.storage.resolve(relative), source);
  const artifact: any = { id: randomUUID(), jobId: job.id, resultId: null, ownerId: owner.id, moduleId: native ? "acg-cellgen" : "dtco", stepId: null, role: native ? "gds" : "dtco-evidence", relativePath: relative, mediaType: "application/octet-stream", sizeBytes: source.length, sha256: sha(source), visibility: "private", createdAt: new Date().toISOString() };
  if (native) {
    const id = randomUUID(), at = new Date().toISOString(); artifact.resultId = id;
    repos.results.insert({ schemaVersion: "eda.result.v1", id, moduleId: "acg-cellgen", ownerId: owner.id, lifecycle: "private", title: "Test-only generation", summary: {}, data: {}, artifactIds: [artifact.id], createdAt: at, updatedAt: at, publishedAt: null,
      provenance: { origin: "computed", jobId: job.id, ownerId: owner.id, inputManifestSha256: sha(""), parameters: {}, capabilityVersion: "1", toolConfigurations: [], toolVersions: {}, parserId: "acg-cellgen", parserVersion: "1", createdAt: at } });
    repos.database.sqlite.prepare("UPDATE jobs SET status='succeeded',result_id=? WHERE id=?").run(id, job.id);
  }
  repos.artifacts.insert(artifact);
  return { app, artifact, headers: { cookie: "eda_session=" + session.sessionId }, otherHeaders: { cookie: "eda_session=" + otherSession.sessionId } };
}
function successfulRenderer(mutate?: (directory: string) => Promise<void>) {
  return vi.spyOn(SafeProcessRunner.prototype, "run").mockImplementation(async (_key, options) => {
    const input = await fs.readFile(path.join(options.cwd, "input/layout.gds"));
    await fs.mkdir(path.join(options.cwd, "preview"));
    await fs.writeFile(path.join(options.cwd, "preview/layout.png"), png);
    await fs.writeFile(path.join(options.cwd, "preview/manifest.json"), JSON.stringify({ results: [{ status: "available", gdsPath: "input/layout.gds", previewPath: "preview/layout.png", sourceSha256: sha(input) }] }));
    await mutate?.(options.cwd);
    return { exitCode: 0, signal: null, processId: 1, processGroupId: 1, timedOut: false, outputLimitExceeded: false };
  });
}
describe("DTCO retained GDS preview", () => {
  it("serves only authorized actual DTCO GDS and caches successful rendering", async () => {
    const { app, artifact, headers, otherHeaders } = await setup(); const run = successfulRenderer();
    try {
      const url = "/api/dtco/artifacts/" + artifact.id + "/preview";
      expect((await app.inject({ url, headers: otherHeaders })).statusCode).toBe(404);
      expect((await app.inject({ url: "/api/dtco/artifacts/missing/preview", headers })).statusCode).toBe(404);
      const first = await app.inject({ url, headers }); expect(first.statusCode).toBe(200); expect(first.headers["content-type"]).toBe("image/png"); expect(first.rawPayload).toEqual(png);
      expect((await app.inject({ url, headers })).statusCode).toBe(200); expect(run).toHaveBeenCalledTimes(1);
      await fs.writeFile(app.eda.storage.resolve(artifact.relativePath), "changed");
      expect((await app.inject({ url, headers })).statusCode).toBe(422);
    } finally { await app.close(); }
  });
  it("keeps native generated GDS owner-scoped even if published and rejects broken job/result/role bindings", async () => {
    // Test-only renderer output; actual native image proof is validated separately.
    const { app, artifact, headers, otherHeaders } = await setup(true); const run = successfulRenderer();
    try {
      const url = "/api/dtco/artifacts/" + artifact.id + "/preview", db = app.eda.database.sqlite;
      db.prepare("UPDATE artifacts SET visibility='published' WHERE id=?").run(artifact.id);
      expect((await app.inject({ url, headers: otherHeaders })).statusCode).toBe(404);
      expect((await app.inject({ url })).statusCode).not.toBe(200);
      expect((await app.inject({ url, headers })).statusCode).toBe(200);
      db.prepare("UPDATE artifacts SET role='pv' WHERE id=?").run(artifact.id);
      expect((await app.inject({ url, headers })).statusCode).toBe(404);
      db.prepare("UPDATE artifacts SET role='gds' WHERE id=?").run(artifact.id);
      db.prepare("UPDATE jobs SET status='failed' WHERE id=?").run(artifact.jobId);
      expect((await app.inject({ url, headers })).statusCode).toBe(404);
      db.prepare("UPDATE jobs SET status='succeeded',result_id=NULL WHERE id=?").run(artifact.jobId);
      expect((await app.inject({ url, headers })).statusCode).toBe(404);
      expect(run).toHaveBeenCalledTimes(1);
    } finally { await app.close(); }
  });
  it.each(["growth", "truncation"])("rejects source %s after initial handle stat and always closes the handle", async mutation => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), "preview-read-race-")); roots.push(root);
    const filename = path.join(root, "layout.gds"), original = Buffer.from("bounded-source"); await fs.writeFile(filename, original);
    const open = fs.open.bind(fs); let closed: ReturnType<typeof vi.spyOn> | undefined;
    vi.spyOn(fs, "open").mockImplementation(async (file, flags, mode) => {
      const handle = await open(file, flags, mode), stat = handle.stat.bind(handle); let first = true;
      closed = vi.spyOn(handle, "close");
      vi.spyOn(handle, "stat").mockImplementation(async () => {
        const value = await stat();
        if (first) { first = false; if (mutation === "growth") await fs.appendFile(filename, "extra"); else await fs.truncate(filename, 0); }
        return value;
      });
      return handle;
    });
    await expect(readBoundedPreviewFile(filename, 16 * 1024 * 1024, original.length, sha(original))).rejects.toMatchObject({ statusCode: 422 });
    expect(closed).toHaveBeenCalledTimes(1);
  });
  it("rejects a sparse oversized file, mismatched size/hash, and a leaf symlink without readFile", async () => {
    const root = await fs.mkdtemp(path.join(os.tmpdir(), "preview-read-bounds-")); roots.push(root);
    const filename = path.join(root, "layout.gds"); await fs.writeFile(filename, "small");
    await expect(readBoundedPreviewFile(filename, 16, 4)).rejects.toMatchObject({ statusCode: 422 });
    await expect(readBoundedPreviewFile(filename, 16, 5, sha("other"))).rejects.toMatchObject({ statusCode: 422 });
    await fs.symlink(filename, path.join(root, "link.gds"));
    await expect(readBoundedPreviewFile(path.join(root, "link.gds"), 16, 5)).rejects.toThrow();
    await fs.truncate(filename, 100 * 1024 * 1024);
    await expect(readBoundedPreviewFile(filename, 16 * 1024 * 1024, 5)).rejects.toMatchObject({ statusCode: 422 });
  });
  it.each(["png-symlink", "manifest-symlink", "directory-symlink", "png-oversize", "manifest-oversize", "malformed-png", "malformed-manifest"])("rejects %s renderer output and cleans its workspace", async mutation => {
    const { app, artifact } = await setup(); let work = "";
    successfulRenderer(async directory => {
      work = directory;
      const pngPath = path.join(directory, "preview/layout.png"), manifestPath = path.join(directory, "preview/manifest.json");
      if (mutation === "png-symlink" || mutation === "manifest-symlink") {
        const target = mutation === "png-symlink" ? pngPath : manifestPath;
        await fs.rename(target, target + ".real"); await fs.symlink(target + ".real", target);
      } else if (mutation === "directory-symlink") {
        await fs.rename(path.join(directory, "preview"), path.join(directory, "real-preview")); await fs.symlink(path.join(directory, "real-preview"), path.join(directory, "preview"));
      } else if (mutation === "png-oversize") await fs.truncate(pngPath, 4 * 1024 * 1024 + 1);
      else if (mutation === "manifest-oversize") await fs.truncate(manifestPath, 64 * 1024 + 1);
      else if (mutation === "malformed-png") await fs.writeFile(pngPath, "not a PNG");
      else await fs.writeFile(manifestPath, "not JSON");
    });
    const service = new DtcoGdsPreviewService(app.eda.repositories, app.eda.storage);
    try { await expect(service.preview(artifact)).rejects.toMatchObject({ statusCode: 422 }); await expect(fs.stat(work)).rejects.toThrow(); }
    finally { await service.close(); await app.close(); }
  });
  it("rejects path escape, symlink escape and changed artifact content before rendering", async () => {
    const { app, artifact } = await setup(); const run = successfulRenderer();
    try {
      const service = new DtcoGdsPreviewService(app.eda.repositories, app.eda.storage);
      await expect(service.preview({ ...artifact, relativePath: "../outside.gds" })).rejects.toMatchObject({ statusCode: 422 });
      await fs.symlink("/etc/passwd", app.eda.storage.resolve("escape.gds"));
      await expect(service.preview({ ...artifact, relativePath: "escape.gds" })).rejects.toMatchObject({ statusCode: 422 });
      await expect(service.preview({ ...artifact, sha256: "0".repeat(64) })).rejects.toMatchObject({ statusCode: 422 });
      expect(run).not.toHaveBeenCalled(); service.close();
    } finally { await app.close(); }
  });
  it("deduplicates equal requests, bounds concurrent rendering, and cleans failed workspaces", async () => {
    const { app, artifact } = await setup();
    let release!: () => void; const gate = new Promise<void>(resolve => { release = resolve; }); let work = "";
    const run = vi.spyOn(SafeProcessRunner.prototype, "run").mockImplementation(async (_key, options) => {
      work = options.cwd; await gate;
      return { exitCode: 1, signal: null, processId: 1, processGroupId: 1, timedOut: true, outputLimitExceeded: false };
    });
    const service = new DtcoGdsPreviewService(app.eda.repositories, app.eda.storage);
    try {
      const a = service.preview(artifact), b = service.preview(artifact);
      const outcomes = Promise.allSettled([a, b]);
      await vi.waitFor(() => expect(run).toHaveBeenCalledTimes(1), { timeout: 5000 });
      const changed = Buffer.from("other-source"); await fs.writeFile(app.eda.storage.resolve("other.gds"), changed);
      const second = service.preview({ ...artifact, relativePath: "other.gds", sha256: sha(changed), sizeBytes: changed.length });
      const secondOutcome = Promise.allSettled([second]);
      release(); expect((await outcomes).every(r => r.status === "rejected")).toBe(true);
      expect((await secondOutcome)[0]?.status).toBe("rejected");
      await expect(fs.stat(work)).rejects.toThrow(); expect(run).toHaveBeenCalledTimes(2);
    } finally { release(); service.close(); await app.close(); }
  });
});
