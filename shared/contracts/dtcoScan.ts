/** Versioned input contract. Numeric technology limits and defaults must come from the lock source. */
export type DtcoParameterSource = "geometry" | "model-card" | "proxy";
export interface DtcoScanLock {
  version: 1;
  /** Omitted together only for legacy v1 locks using 0.42 µm on both axes. */
  widthStepUm?: number;
  lengthStepUm?: number;
  source: { ref: string; hash: string };
  bounds: { widthUm: { min: number; max: number }; lengthUm: { min: number; max: number } };
  defaultAxes: { widthsUm: number[]; lengthsUm: number[] };
  normalizedClockPeriodNs: number;
  variables: { name: string; parameterSource: DtcoParameterSource }[];
}
export interface DtcoScanRequest {
  widthsUm?: number[];
  lengthsUm?: number[];
  seeds: number[];
}
export interface DtcoScanPoint { widthUm: number; lengthUm: number; seed: number }
export type DtcoScanValidation =
  | { ok: true; value: { lock: DtcoScanLock; widthsUm: number[]; lengthsUm: number[]; seeds: number[]; points: DtcoScanPoint[] } }
  | { ok: false; error: { code: 4001; issues: { path: string; message: string }[] } };

type Issue = { path: string; message: string };
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const hash = (v: unknown) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
/** Step sizes are locked independently; omission preserves historical v1 fixtures. */
export function scanGridSteps(lock: Pick<DtcoScanLock, "widthStepUm" | "lengthStepUm">): { widthStepUm: number; lengthStepUm: number } {
  if (lock.widthStepUm === undefined && lock.lengthStepUm === undefined) return { widthStepUm: 0.42, lengthStepUm: 0.42 };
  if (typeof lock.widthStepUm !== "number" || !Number.isFinite(lock.widthStepUm) || lock.widthStepUm <= 0 || typeof lock.lengthStepUm !== "number" || !Number.isFinite(lock.lengthStepUm) || lock.lengthStepUm <= 0) throw new Error("grid steps must both be finite and positive");
  return { widthStepUm: lock.widthStepUm, lengthStepUm: lock.lengthStepUm };
}
export function scanGridIndex(value: number, step: number): number {
  const index = Math.round(value / step);
  if (!Number.isFinite(value) || value <= 0 || !Number.isFinite(step) || step <= 0 || !Number.isSafeInteger(index) || index <= 0 || Math.abs(value / step - index) >= 1e-9) throw new Error("invalid geometry grid coordinate");
  return index;
}
const exact = (v: unknown, keys: string[], path: string, issues: Issue[]): v is Record<string, unknown> => {
  if (!object(v)) { issues.push({ path, message: "must be an object" }); return false; }
  for (const key of Object.keys(v)) if (!keys.includes(key)) issues.push({ path: path + "." + key, message: "unknown field" });
  return true;
};
const axis = (v: unknown, count: number, bounds: unknown, step: number, path: string, issues: Issue[]) => {
  if (!Array.isArray(v) || v.length !== count) { issues.push({ path, message: `must contain exactly ${count} values` }); return; }
  const seen = new Set<number>();
  v.forEach((n: unknown, i: number) => {
    let grid: number;
    try { if (typeof n !== "number") throw new Error("invalid number"); grid = scanGridIndex(n, step); } catch {
      issues.push({ path: `${path}[${i}]`, message: `must be positive, finite and aligned to the locked ${step} um grid` });
      return;
    }
    {
      if (object(bounds) && typeof bounds.min === "number" && typeof bounds.max === "number" && ((n as number) < bounds.min - 1e-9 || (n as number) > bounds.max + 1e-9))
        issues.push({ path: `${path}[${i}]`, message: "outside lock bounds" });
      if (seen.has(grid)) issues.push({ path: `${path}[${i}]`, message: "duplicate value" });
      seen.add(grid);
    }
  });
};
/** Pure validation; callers must reject failures before enqueueing. */
export function validateDtcoScan(lockInput: unknown, requestInput: unknown): DtcoScanValidation {
  const issues: Issue[] = [];
  let steps = { widthStepUm: 0.42, lengthStepUm: 0.42 };
  if (object(lockInput)) {
    try { steps = scanGridSteps(lockInput as Pick<DtcoScanLock, "widthStepUm" | "lengthStepUm">); } catch { issues.push({path: "lock.grid", message: "widthStepUm and lengthStepUm must both be finite and positive"}); }
  }
  if (exact(lockInput, ["version", "source", "bounds", "defaultAxes", "normalizedClockPeriodNs", "variables", "widthStepUm", "lengthStepUm"], "lock", issues)) {
    if (lockInput.version !== 1) issues.push({ path: "lock.version", message: "unsupported version" });
    if (exact(lockInput.source, ["ref", "hash"], "lock.source", issues)) {
      if (typeof lockInput.source.ref !== "string" || !lockInput.source.ref.trim()) issues.push({ path: "lock.source.ref", message: "required" });
      if (!hash(lockInput.source.hash)) issues.push({ path: "lock.source.hash", message: "must be a lowercase SHA-256 digest" });
    }
    if (exact(lockInput.bounds, ["widthUm", "lengthUm"], "lock.bounds", issues)) {
      for (const key of ["widthUm", "lengthUm"]) {
        const b = lockInput.bounds[key];
        if (exact(b, ["min", "max"], "lock.bounds." + key, issues) &&
          (typeof b.min !== "number" || !Number.isFinite(b.min) || b.min <= 0 ||
           typeof b.max !== "number" || !Number.isFinite(b.max) || b.max < b.min))
          issues.push({ path: "lock.bounds." + key, message: "must have finite positive ordered bounds" });
      }
    }
    if (typeof lockInput.normalizedClockPeriodNs !== "number" || !Number.isFinite(lockInput.normalizedClockPeriodNs) || lockInput.normalizedClockPeriodNs <= 0)
      issues.push({ path: "lock.normalizedClockPeriodNs", message: "must be finite and positive" });
    if (!Array.isArray(lockInput.variables)) issues.push({ path: "lock.variables", message: "must be an array" });
    else {
      const names = new Set<string>();
      lockInput.variables.forEach((v: unknown, i: number) => {
        const p = `lock.variables[${i}]`;
        if (!exact(v, ["name", "parameterSource"], p, issues)) return;
        if (typeof v.name !== "string" || !v.name.trim() || names.has(v.name)) issues.push({ path: p + ".name", message: "must be nonempty and unique" });
        else names.add(v.name);
        if (!["geometry", "model-card", "proxy"].includes(v.parameterSource as string)) issues.push({ path: p + ".parameterSource", message: "invalid parameter source" });
      });
    }
    if (Array.isArray(lockInput.variables)) {
      for (const name of ["W_nmos", "L_nmos"]) {
        if (!lockInput.variables.some((v: unknown) => object(v) && v.name === name && v.parameterSource === "geometry"))
          issues.push({ path: "lock.variables", message: `${name} must have geometry parameterSource` });
      }
    }
    if (exact(lockInput.defaultAxes, ["widthsUm", "lengthsUm"], "lock.defaultAxes", issues)) {
      const bounds = object(lockInput.bounds) ? lockInput.bounds : {};
      axis(lockInput.defaultAxes.widthsUm, 11, bounds.widthUm, steps.widthStepUm, "lock.defaultAxes.widthsUm", issues);
      axis(lockInput.defaultAxes.lengthsUm, 5, bounds.lengthUm, steps.lengthStepUm, "lock.defaultAxes.lengthsUm", issues);
    }
  }
  if (exact(requestInput, ["widthsUm", "lengthsUm", "seeds"], "request", issues)) {
    const lock = object(lockInput) ? lockInput : {};
    const defaults = object(lock.defaultAxes) ? lock.defaultAxes : {};
    const bounds = object(lock.bounds) ? lock.bounds : {};
    axis(requestInput.widthsUm === undefined ? defaults.widthsUm : requestInput.widthsUm, 11, bounds.widthUm, steps.widthStepUm, "request.widthsUm", issues);
    axis(requestInput.lengthsUm === undefined ? defaults.lengthsUm : requestInput.lengthsUm, 5, bounds.lengthUm, steps.lengthStepUm, "request.lengthsUm", issues);
    if (!Array.isArray(requestInput.seeds) || requestInput.seeds.length !== 3 ||
        requestInput.seeds.some((s: unknown) => typeof s !== "number" || !Number.isSafeInteger(s) || s < 0 || s > 2147483647) ||
        new Set(requestInput.seeds).size !== 3)
      issues.push({ path: "request.seeds", message: "must contain exactly three unique integers between 0 and 2147483647" });
  }
  if (issues.length) return { ok: false, error: { code: 4001, issues } };
  const lock = structuredClone(lockInput as DtcoScanLock);
  const request = requestInput as DtcoScanRequest;
  const widthsUm = [...(request.widthsUm ?? lock.defaultAxes.widthsUm)];
  const lengthsUm = [...(request.lengthsUm ?? lock.defaultAxes.lengthsUm)];
  const seeds = [...request.seeds];
  const points = widthsUm.flatMap(widthUm => lengthsUm.flatMap(lengthUm => seeds.map(seed => ({ widthUm, lengthUm, seed }))));
  return { ok: true, value: { lock, widthsUm, lengthsUm, seeds, points } };
}
