import { describe, expect, it } from "vitest";
import { validateDtcoScan, type DtcoScanLock } from "../../shared/contracts/dtcoScan";
import { scanStageCacheKey, type DtcoScanIdentity } from "../../server/modules/dtco/scanIdentity";

const h = (c: string) => c.repeat(64);
const lock: DtcoScanLock = {
  version: 1, source: { ref: "test-fixture", hash: h("a") },
  bounds: { widthUm: { min: 0.42, max: 4.62 }, lengthUm: { min: 0.42, max: 2.1 } },
  defaultAxes: { widthsUm: Array.from({ length: 11 }, (_, i) => (i + 1) * 0.42), lengthsUm: Array.from({ length: 5 }, (_, i) => (i + 1) * 0.42) },
  normalizedClockPeriodNs: 1, variables: [{ name: "W_nmos", parameterSource: "geometry" }, { name: "L_nmos", parameterSource: "geometry" }],
};
const identity: DtcoScanIdentity = {
  lock, ownerId: "owner", stage: "S3-libchar", geometry: { widthUm: 0.42, lengthUm: 0.42 },
  sourceHash: h("b"), modelHash: h("c"), toolHash: h("d"), parentHashes: [h("e")], seed: 1,
};
describe("DTCO scan contract", () => {
  it("expands the runtime lock defaults into exactly 165 deterministic points", () => {
    const result = validateDtcoScan(lock, { seeds: [3, 4, 5] });
    expect(result.ok).toBe(true);
    if (!result.ok) return;
    expect(result.value.points).toHaveLength(165);
    expect(result.value.points[0]).toEqual({ widthUm: 0.42, lengthUm: 0.42, seed: 3 });
    expect(result.value.points[164].seed).toBe(5);
    expect(result.value.lock.normalizedClockPeriodNs).toBe(1);
    expect(result.value.lock).not.toBe(lock);
    expect(result.value.lock.defaultAxes).not.toBe(lock.defaultAxes);
  });
  it("rejects invalid axes, seeds, lock data and overrides with 4001", () => {
    const invalid: [unknown, unknown][] = [
      [lock, { seeds: [1, 1, 2] }],
      [lock, { seeds: [-1, 1, 2] }],
      [lock, { seeds: [1, 2, 3], widthsUm: null }],
      [lock, { seeds: [1, 2, 2.5] }],
      [lock, { seeds: [1, 2, 3], widthsUm: [0.42] }],
      [lock, { seeds: [1, 2, 3], widthsUm: [0, ...lock.defaultAxes.widthsUm.slice(1)] }],
      [lock, { seeds: [1, 2, 3], lengthsUm: [0.43, ...lock.defaultAxes.lengthsUm.slice(1)] }],
      [lock, { seeds: [1, 2, 3], lengthsUm: [2.52, ...lock.defaultAxes.lengthsUm.slice(1)] }],
      [lock, { seeds: [1, 2, 3], normalizedClockPeriodNs: 10 }],
      [{ ...lock, normalizedClockPeriodNs: Infinity }, { seeds: [1, 2, 3] }],
      [{ ...lock, source: { ...lock.source, hash: "" } }, { seeds: [1, 2, 3] }],
      [{ ...lock, variables: [{ name: "x", parameterSource: "unknown" }] }, { seeds: [1, 2, 3] }],
      [{ ...lock, unexpected: 1 }, { seeds: [1, 2, 3] }],
    ];
    for (const [l, r] of invalid) {
      const result = validateDtcoScan(l, r);
      expect(result.ok).toBe(false);
      if (!result.ok) expect(result.error.code).toBe(4001);
    }
  });
  it("shares seed-independent stages and isolates Ibex seeds", () => {
    for (const stage of ["S1-iv", "S2-substitute", "benchmark-gate", "S3-libchar"] as const) {
      expect(scanStageCacheKey({ ...identity, stage, seed: 1 })).toBe(scanStageCacheKey({ ...identity, stage, seed: 2 }));
    }
    expect(scanStageCacheKey({ ...identity, stage: "S4-ibex", seed: 1 })).not.toBe(scanStageCacheKey({ ...identity, stage: "S4-ibex", seed: 2 }));
  });
  it("invalidates on changed lock, inputs, parents or tenant and refuses ambiguous hashes", () => {
    const key = scanStageCacheKey(identity);
    expect(scanStageCacheKey({ ...identity, lock: { ...lock, normalizedClockPeriodNs: 2 } })).not.toBe(key);
    expect(scanStageCacheKey({ ...identity, modelHash: h("f") })).not.toBe(key);
    expect(scanStageCacheKey({ ...identity, parentHashes: [h("f")] })).not.toBe(key);
    expect(scanStageCacheKey({ ...identity, ownerId: "other" })).not.toBe(key);
    expect(() => scanStageCacheKey({ ...identity, toolHash: "" })).toThrow();
    expect(() => scanStageCacheKey({ ...identity, parentHashes: [] })).toThrow();
    expect(() => scanStageCacheKey({ ...identity, stage: "S4-ibex", seed: undefined })).toThrow();
  });
});
