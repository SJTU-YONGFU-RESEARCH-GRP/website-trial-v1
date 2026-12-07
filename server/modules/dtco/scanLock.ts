import { createHash } from "node:crypto";
import { readFile, realpath } from "node:fs/promises";
import path from "node:path";
import { validateDtcoScan, type DtcoScanLock } from "../../../shared/contracts/dtcoScan.ts";

export type ScanAssetRole = "model" | "teaching-cells" | "ibex-rtl" | "sdc-template" | "tech" | "lef" | "gds" | "rcx" | "other";
export interface ScanAsset { role: ScanAssetRole; path: string; sha256: string }
export interface ScanTool { name: string; path: string; version: string; sha256: string }
export interface ScanExecutionManifest {
  version: 1;
  lock: DtcoScanLock;
  assets: ScanAsset[];
  tools: ScanTool[];
  conditions: { supplyVolts: number; temperatureC: number };
  design: { nmosModel: string; teachingCells: string[]; ibexTop: string };
}
export interface LoadedScanLock {
  manifest: ScanExecutionManifest;
  digest: string;
  assets: (ScanAsset & { absolutePath: string })[];
  tools: (ScanTool & { absolutePath: string })[];
  sdcTemplate: string;
}
export type ScanLockLoadResult = { available: true; lock: DtcoScanLock; value: LoadedScanLock } | { available: false; reason: string };
const roles: ScanAssetRole[] = ["model", "teaching-cells", "ibex-rtl", "sdc-template", "tech", "lef", "gds", "rcx", "other"];
const required: ScanAssetRole[] = ["model", "teaching-cells", "ibex-rtl", "sdc-template", "tech", "lef", "gds", "rcx"];
const obj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const exact = (v: unknown, keys: string[]) => obj(v) && Object.keys(v).every(k => keys.includes(k));
const nonempty = (v: unknown): v is string => typeof v === "string" && v.trim().length > 0;
const isHash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const sha256 = (v: Uint8Array | string) => createHash("sha256").update(v).digest("hex");
function deepFreeze<T>(value: T): T {
  if (value && typeof value === "object") {
    for (const child of Object.values(value)) deepFreeze(child);
    Object.freeze(value);
  }
  return value;
}
function canonical(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (obj(v)) return `{${Object.keys(v).sort().map(k => `${JSON.stringify(k)}:${canonical(v[k])}`).join(",")}}`;
  return JSON.stringify(v);
}
function validateManifest(raw: unknown): raw is ScanExecutionManifest {
  if (!exact(raw, ["version", "lock", "assets", "tools", "conditions", "design"]) || !obj(raw)) return false;
  if (raw.version !== 1 || !validateDtcoScan(raw.lock, { seeds: [0, 1, 2] }).ok) return false;
  if (!Array.isArray(raw.assets) || !raw.assets.every((a: unknown) => exact(a, ["role", "path", "sha256"]) && obj(a) && roles.includes(a.role as ScanAssetRole) && nonempty(a.path) && !path.isAbsolute(a.path) && isHash(a.sha256))) return false;
  const assets = raw.assets as ScanAsset[];
  if (!required.every(role => assets.some(a => a.role === role)) || assets.filter(a => a.role === "sdc-template").length !== 1) return false;
  if (new Set(raw.assets.map((a: ScanAsset) => a.path)).size !== raw.assets.length) return false;
  if (!Array.isArray(raw.tools) || !raw.tools.length || !raw.tools.every((t: unknown) => exact(t, ["name", "path", "version", "sha256"]) && obj(t) && nonempty(t.name) && nonempty(t.path) && nonempty(t.version) && isHash(t.sha256))) return false;
  if (new Set(raw.tools.map((t: ScanTool) => t.name)).size !== raw.tools.length) return false;
  if (!exact(raw.conditions, ["supplyVolts", "temperatureC"]) || !obj(raw.conditions) || typeof raw.conditions.supplyVolts !== "number" || !Number.isFinite(raw.conditions.supplyVolts) || raw.conditions.supplyVolts <= 0 || typeof raw.conditions.temperatureC !== "number" || !Number.isFinite(raw.conditions.temperatureC)) return false;
  if (!exact(raw.design, ["nmosModel", "teachingCells", "ibexTop"]) || !obj(raw.design) || !nonempty(raw.design.nmosModel) || !nonempty(raw.design.ibexTop) || !Array.isArray(raw.design.teachingCells) || !raw.design.teachingCells.length || !raw.design.teachingCells.every(nonempty) || new Set(raw.design.teachingCells).size !== raw.design.teachingCells.length) return false;
  return true;
}
/** Render only a fully validated template, using the lock's clock period. */
export function renderScanSdc(lock: DtcoScanLock, template: string): string {
  if (!validateDtcoScan(lock, { seeds: [0, 1, 2] }).ok) throw new Error("invalid scan lock");
  const placeholders = template.match(/\{\{[^{}]*\}\}/g) ?? [];
  if (placeholders.length !== 1 || placeholders[0] !== "{{CLOCK_PERIOD_NS}}" || template.replace("{{CLOCK_PERIOD_NS}}", "").includes("{{") || template.replace("{{CLOCK_PERIOD_NS}}", "").includes("}}")) throw new Error("invalid SDC template placeholders");
  return template.replace("{{CLOCK_PERIOD_NS}}", String(lock.normalizedClockPeriodNs));
}
async function readVerified(base: string, name: string, hash: string, relativeOnly: boolean): Promise<{ absolutePath: string; bytes: Buffer }> {
  if (relativeOnly && path.isAbsolute(name)) throw new Error("asset path must be relative");
  const absolutePath = path.resolve(base, name);
  if (relativeOnly && (absolutePath === base || !absolutePath.startsWith(base + path.sep))) throw new Error("asset path escapes manifest directory");
  const real = await realpath(absolutePath);
  if (relativeOnly && real !== absolutePath) throw new Error("asset path contains a symlink");
  const bytes = await readFile(real);
  if (sha256(bytes) !== hash) throw new Error("file hash mismatch");
  return { absolutePath: real, bytes };
}
/** The environment supplies a manifest path; absence or invalid input is unavailable. */
export async function loadScanLock(manifestPath: string | undefined = process.env.EDA_DTCO_SCAN_LOCK): Promise<ScanLockLoadResult> {
  if (!manifestPath?.trim()) return { available: false, reason: "EDA_DTCO_SCAN_LOCK is not configured" };
  try {
    const manifestReal = await realpath(manifestPath);
    const base = path.dirname(manifestReal);
    const raw: unknown = JSON.parse(await readFile(manifestReal, "utf8"));
    if (!validateManifest(raw)) return { available: false, reason: "invalid scan execution manifest" };
    const manifest = structuredClone(raw);
    const assets: LoadedScanLock["assets"] = [];
    let sdcTemplate = "";
    for (const asset of manifest.assets) {
      const result = await readVerified(base, asset.path, asset.sha256, true);
      assets.push({ ...asset, absolutePath: result.absolutePath });
      if (asset.role === "sdc-template") sdcTemplate = result.bytes.toString("utf8");
    }
    renderScanSdc(manifest.lock, sdcTemplate);
    const tools: LoadedScanLock["tools"] = [];
    for (const tool of manifest.tools) {
      const result = await readVerified(base, tool.path, tool.sha256, false);
      tools.push({ ...tool, absolutePath: result.absolutePath });
    }
    // Paths are bindings, not content: relocating identical inputs leaves the digest unchanged.
    const digest = sha256(canonical({ version: manifest.version, lock: manifest.lock, conditions: manifest.conditions, design: manifest.design,
      assets: manifest.assets.map(({ role, sha256: hash }) => ({ role, hash })),
      tools: manifest.tools.map(({ name, version, sha256: hash }) => ({ name, version, hash })) }));
    const value = deepFreeze({ manifest, digest, assets, tools, sdcTemplate });
    return { available: true, lock: value.manifest.lock, value };
  } catch (error) {
    return { available: false, reason: `scan lock unavailable: ${error instanceof Error ? error.message : "unknown error"}` };
  }
}
