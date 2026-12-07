import { afterEach, describe, expect, it } from "vitest";
import { createHash } from "node:crypto";
import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import type { LoadedScanLock } from "../../server/modules/dtco/scanLock.ts";
import { verifyNgspiceStartup, verifyNgspiceEnvironment, verifyNgspiceWorkspace } from "../../server/modules/dtco/scanNgspiceStartup.ts";

const roots: string[] = [];
afterEach(async () => { await Promise.all(roots.splice(0).map(p => rm(p, {recursive:true,force:true}))); });
describe("locked ngspice startup", () => {
  it("binds actual startup bytes to the locked asset and detects changes", async () => {
    const dir = await mkdtemp(path.join(os.tmpdir(), "scan-startup-")); roots.push(dir);
    const systemPath = path.join(dir, "spinit"), frozen = path.join(dir, "frozen");
    await writeFile(systemPath, "set seed\n"); await writeFile(frozen, "set seed\n");
    const sha256 = createHash("sha256").update("set seed\n").digest("hex");
    const loaded = {assets:[{role:"other",path:"sources/ngspice-spinit",absolutePath:frozen,sha256}]} as unknown as LoadedScanLock;
    const config = {systemPath,assetPath:"sources/ngspice-spinit"};
    await expect(verifyNgspiceStartup(loaded, config)).resolves.toBeUndefined();
    await writeFile(systemPath, "changed\n");
    await expect(verifyNgspiceStartup(loaded, config)).rejects.toThrow("bytes changed");
    await writeFile(systemPath, "set seed\n"); await writeFile(frozen, "changed\n");
    await expect(verifyNgspiceStartup(loaded, config)).rejects.toThrow("bytes changed");
    await expect(verifyNgspiceStartup(loaded, {systemPath} as never)).rejects.toThrow("invalid");
  });
  it("rejects startup overrides and unexpected isolated user or child initialization", async () => {
    expect(() => verifyNgspiceEnvironment([{environment:{},environmentNames:[]}])).not.toThrow();
    expect(() => verifyNgspiceEnvironment([{environment:{SPICE_SCRIPTS:"/tmp"},environmentNames:[]}])).toThrow("override");
    expect(() => verifyNgspiceEnvironment([{environment:{},environmentNames:["SPICE_USERINIT_DIR"]}])).toThrow("override");
    const dir = await mkdtemp(path.join(os.tmpdir(), "scan-startup-")); roots.push(dir);
    await mkdir(path.join(dir,"output","iv"), {recursive:true});
    await verifyNgspiceWorkspace(dir);
    await writeFile(path.join(dir,"output","iv",".spiceinit"), "set override\n");
    await expect(verifyNgspiceWorkspace(dir)).rejects.toThrow(".spiceinit");
  });
});
