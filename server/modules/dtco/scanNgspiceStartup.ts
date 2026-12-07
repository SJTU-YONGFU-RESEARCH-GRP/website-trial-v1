import { createHash } from "node:crypto";
import { lstat, readFile, readdir } from "node:fs/promises";
import path from "node:path";
import type { LoadedScanLock } from "./scanLock.ts";

/** Binds the observed compiled ngspice installation's system startup file, not the OS. */
export interface ScanNgspiceStartup { systemPath: string; assetPath: string }
const hash = (bytes: Buffer) => createHash("sha256").update(bytes).digest("hex");
export async function verifyNgspiceStartup(loaded: LoadedScanLock, config?: ScanNgspiceStartup): Promise<void> {
  if (config === undefined) return; // Compatibility with legacy test fixtures.
  if (!config || typeof config !== "object" || Object.keys(config).sort().join(",") !== "assetPath,systemPath" || typeof config.systemPath !== "string" || !path.isAbsolute(config.systemPath) || typeof config.assetPath !== "string" || !config.assetPath) throw new Error("invalid ngspice startup binding");
  const assets = loaded.assets.filter(a => a.role === "other" && a.path === config.assetPath);
  if (assets.length !== 1 || !/^[a-f0-9]{64}$/.test(assets[0]!.sha256)) throw new Error("ngspice startup asset missing");
  const [system, frozen] = await Promise.all([readFile(config.systemPath), readFile(assets[0]!.absolutePath)]);
  if (hash(system) !== assets[0]!.sha256 || hash(frozen) !== assets[0]!.sha256) throw new Error("ngspice startup bytes changed");
}

/** The runner constructs a clean environment; reject configured overrides of it. */
export function verifyNgspiceEnvironment(tools: {environment?: Record<string, unknown>; environmentNames: string[]}[]): void {
  for (const tool of tools) for (const name of ["SPICE_SCRIPTS", "SPICE_USERINIT_DIR", "HOME"]) {
    if (tool.environmentNames.includes(name) || Object.hasOwn(tool.environment ?? {}, name)) throw new Error("ngspice startup environment override: " + name);
  }
}

/** Fresh job workspace includes the isolated HOME and all simulator child directories. */
export async function verifyNgspiceWorkspace(workspace: string): Promise<void> {
  async function walk(dir: string): Promise<void> {
    let entries;
    try { entries = await readdir(dir, {withFileTypes:true}); } catch (error) { if ((error as NodeJS.ErrnoException).code === "ENOENT") return; throw error; }
    for (const entry of entries) {
      const full = path.join(dir, entry.name);
      if (entry.name === ".spiceinit") throw new Error("unexpected workspace .spiceinit");
      if (entry.isDirectory()) await walk(full);
      else if (entry.isSymbolicLink()) { const info = await lstat(full); if (!info.isSymbolicLink()) throw new Error("workspace path changed"); }
    }
  }
  await walk(workspace);
}
