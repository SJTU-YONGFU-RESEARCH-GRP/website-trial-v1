import fsp from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { expect, it, vi } from "vitest";
import { createEdaApp } from "../../server/app/app.ts";
import { loadConfig } from "../../server/app/config.ts";
import { ScanRepository } from "../../server/modules/dtco/scanRepository.ts";
import { createDefaultModuleRegistry } from "../../server/app/modules/defaultRegistry.ts";

it("exposes unavailable lock honestly and rejects invalid admission without reserving runs", async () => {
  vi.stubEnv("EDA_DTCO_SCAN_LOCK", "");
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), "m0-scan-api-"));
  const app = await createEdaApp({ config: loadConfig({ NODE_ENV: "test", EDA_STORAGE_ROOT: root }), registry: createDefaultModuleRegistry(), startWorkers: false, serveFrontend: false, logger: false });
  try {
    const response = await app.inject({ method: "GET", url: "/api/dtco/scan/options" });
    expect(response.statusCode).toBe(200);
    expect(response.json().data).toMatchObject({ available: false, lock: null, lockDigest: null });
    expect(response.json().data.reason).toContain("EDA_DTCO_SCAN_LOCK");
    const invalid = await app.inject({ method: "POST", url: "/api/dtco/scans", payload: { request: {}, submissionKey: "bad" } });
    expect(invalid.statusCode).toBe(400);
    expect(invalid.json().error.code).toBe("4001");
    const unavailable = await app.inject({ method: "POST", url: "/api/dtco/scans", payload: { request: { seeds: [0,1,2] }, submissionKey: "valid-request-key-0001", lockDigest: "0".repeat(64) } });
    expect(unavailable.statusCode).toBe(409);
    expect(unavailable.json().error.code).toBe("SCAN_UNAVAILABLE");
    expect(app.eda.database.sqlite.prepare("SELECT COUNT(*) n FROM dtco_scan_runs").get()?.n).toBe(0);
  } finally { await app.close(); await fsp.rm(root, { recursive: true, force: true }); vi.unstubAllEnvs(); }
});

it("returns owner-scoped sanitized scan history and per-run graph", async () => {
  const root = await fsp.mkdtemp(path.join(os.tmpdir(), "m0-scan-read-api-"));
  const app = await createEdaApp({ config: loadConfig({ NODE_ENV: "test", EDA_STORAGE_ROOT: root }), registry: createDefaultModuleRegistry(), startWorkers: false, serveFrontend: false, logger: false });
  try {
    await app.inject({method:"GET",url:"/api/dtco/scans"});
    const owner=app.eda.repositories.users.findByUsername("public-runner")!.id;
    const other=app.eda.repositories.users.create({username:"other-scan-owner",password:"valid test password"}).id;
    const scans=new ScanRepository(app.eda.database);
    const lock={version:1,source:{ref:"/secret/lock.json",hash:"a".repeat(64)},bounds:{widthUm:{min:.42,max:5},lengthUm:{min:.42,max:3}},defaultAxes:{widthsUm:Array.from({length:11},(_,i)=>(i+1)*.42),lengthsUm:Array.from({length:5},(_,i)=>(i+1)*.42)},normalizedClockPeriodNs:10,variables:[{name:"W_nmos",parameterSource:"geometry"},{name:"L_nmos",parameterSource:"geometry"}]};
    const own=scans.reserve(owner,"own",lock,{seeds:[1,2,3]},{model:"b".repeat(64)});
    const foreign=scans.reserve(other,"foreign",lock,{seeds:[1,2,3]},{model:"b".repeat(64)});
    const list=await app.inject({method:"GET",url:"/api/dtco/scans"});
    expect(list.json().data).toHaveLength(1); expect(list.json().data[0].id).toBe(own.id); expect(list.body).not.toContain("/secret/");
    const detail=await app.inject({method:"GET",url:`/api/dtco/scans/${own.id}`});
    expect(detail.statusCode).toBe(200); expect(detail.json().data.runs).toHaveLength(165); expect(detail.body).not.toContain("/secret/");
    expect((await app.inject({method:"GET",url:`/api/dtco/scans/${foreign.id}`})).statusCode).toBe(404);
  } finally { await app.close(); await fsp.rm(root,{recursive:true,force:true}); }
});
