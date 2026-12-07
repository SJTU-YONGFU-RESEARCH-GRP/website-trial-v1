import { createHash } from "node:crypto";
import { scanGridIndex, scanGridSteps, validateDtcoScan, type DtcoScanLock } from "../../../shared/contracts/dtcoScan.ts";

export type DtcoScanStage = "S1-iv" | "S2-substitute" | "benchmark-gate" | "S3-libchar" | "S4-ibex";
export interface DtcoScanIdentity {
  lock: DtcoScanLock;
  ownerId: string;
  stage: DtcoScanStage;
  geometry: { widthUm: number; lengthUm: number };
  sourceHash: string;
  modelHash: string;
  toolHash: string;
  parentHashes: string[];
  seed?: number;
}
const digestPattern = /^[a-f0-9]{64}$/;
const stages: DtcoScanStage[] = ["S1-iv", "S2-substitute", "benchmark-gate", "S3-libchar", "S4-ibex"];
function canonical(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    return `{${Object.keys(obj).sort().map(k => `${JSON.stringify(k)}:${canonical(obj[k])}`).join(",")}}`;
  }
  if (value === undefined || typeof value === "number" && !Number.isFinite(value)) throw new Error("non-canonical value");
  return JSON.stringify(value);
}
/** The digest is scoped to the owner and all inputs; only Ibex varies by seed. */
export function scanStageCacheKey(input: DtcoScanIdentity): string {
  if (!input || typeof input !== "object" || Object.keys(input).some(k => !["lock", "ownerId", "stage", "geometry", "sourceHash", "modelHash", "toolHash", "parentHashes", "seed"].includes(k))) throw new Error("invalid identity fields");
  if (!validateDtcoScan(input.lock, { seeds: [0, 1, 2] }).ok) throw new Error("invalid scan lock");
  if (typeof input.ownerId !== "string" || !input.ownerId.trim()) throw new Error("ownerId is required");
  if (!stages.includes(input.stage)) throw new Error("invalid stage");
  if (!input.geometry || Object.keys(input.geometry).some(k => !["widthUm", "lengthUm"].includes(k))) throw new Error("invalid geometry");
  const { widthUm, lengthUm } = input.geometry;
  const steps = scanGridSteps(input.lock);
  for (const [value, bound, step] of [[widthUm, input.lock.bounds.widthUm, steps.widthStepUm], [lengthUm, input.lock.bounds.lengthUm, steps.lengthStepUm]] as const) {
    scanGridIndex(value, step);
    if (value < bound.min - 1e-9 || value > bound.max + 1e-9) throw new Error("invalid geometry");
  }
  if (![input.sourceHash, input.modelHash, input.toolHash].every(v => typeof v === "string" && digestPattern.test(v))) throw new Error("invalid input hash");
  if (!Array.isArray(input.parentHashes) || !input.parentHashes.every(v => typeof v === "string" && digestPattern.test(v)) || (input.stage !== "S1-iv" && input.parentHashes.length === 0)) throw new Error("invalid parent hashes");
  if (input.seed !== undefined && (!Number.isSafeInteger(input.seed) || input.seed < 0 || input.seed > 2147483647)) throw new Error("invalid seed");
  if (input.stage === "S4-ibex" && input.seed === undefined) throw new Error("Ibex requires a seed");
  const identity = {
    version: 1, lock: input.lock, ownerId: input.ownerId, stage: input.stage,
    geometry: { widthGrid: scanGridIndex(widthUm, steps.widthStepUm), lengthGrid: scanGridIndex(lengthUm, steps.lengthStepUm) },
    sourceHash: input.sourceHash, modelHash: input.modelHash, toolHash: input.toolHash, parentHashes: input.parentHashes,
  };
  const digest = createHash("sha256").update(canonical(identity)).digest("hex");
  return input.stage === "S4-ibex" ? `${digest}:seed:${input.seed}` : digest;
}
