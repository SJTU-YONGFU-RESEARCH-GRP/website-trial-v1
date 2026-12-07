import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { DtcoScanInput, parseScanList, validateScanInput } from "../../../src/pages/dtco/DtcoScanInput";
import type { DtcoScanLock } from "../../../shared/contracts/dtcoScan";

const lock: DtcoScanLock = {
  version: 1, source: { ref: "test-lock", hash: "a".repeat(64) },
  bounds: { widthUm: { min: 0.42, max: 4.62 }, lengthUm: { min: 0.42, max: 2.1 } },
  defaultAxes: { widthsUm: Array.from({ length: 11 }, (_, i) => Number(((i + 1) * .42).toFixed(2))), lengthsUm: [.42, .84, 1.26, 1.68, 2.1] },
  normalizedClockPeriodNs: 20,
  variables: [{ name: "W_nmos", parameterSource: "geometry" }, { name: "L_nmos", parameterSource: "geometry" }],
};
const widths = lock.defaultAxes.widthsUm.join(", ");
const lengths = lock.defaultAxes.lengthsUm.join(", ");

describe("DTCO scan input", () => {
  it("renders an unavailable lock without invented axes", () => {
    const html = renderToStaticMarkup(createElement(DtcoScanInput, { lock: null, unavailableReason: "No source configured", onSubmit: vi.fn() }));
    expect(html).toContain("Authoritative scan lock unavailable");
    expect(html).toContain("No source configured");
    expect(html).toContain("disabled");
    expect(html).not.toContain("0.42");
  });
  it("renders the lock, editable defaults, units, count and disclosed seeds", () => {
    const html = renderToStaticMarkup(createElement(DtcoScanInput, { lock, onSubmit: vi.fn() }));
    expect(html).toContain("test-lock");
    expect(html).toContain("20 ns");
    expect(html).toContain("0.42 µm");
    expect(html).toContain("165 runs");
    expect(html).toContain("0, 1, 2");
    expect(html).toContain(widths);
  });
  it("validates inputs through the shared contract and rejects missing, duplicate and off-grid entries", () => {
    expect(validateScanInput(lock, widths, lengths, "0, 1, 2").ok).toBe(true);
    expect(validateScanInput(lock, widths, lengths, "0, 0, 2").ok).toBe(false);
    expect(validateScanInput(lock, widths, lengths, "0, , 2").ok).toBe(false);
    expect(validateScanInput(lock, widths.replace("0.42", "0.43"), lengths, "0, 1, 2").ok).toBe(false);
    expect(Number.isNaN(parseScanList("1, , 3")[1])).toBe(true);
  });
});
