import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { transportValuesEqual } from '../../server/modules/acgCellgen/stagedTransportEquality.ts';

// Retained v8 diagnostic: authenticated transport receipt and controller stdout.
const fixture = JSON.parse(readFileSync(new URL('../fixtures/staged-transport-v8.json', import.meta.url), 'utf8'));
describe('authenticated transport values', () => {
  it('accepts the real equivalent receipt despite Python key ordering', () => {
    expect(JSON.stringify(fixture.receiptCommandResult)).not.toBe(JSON.stringify(fixture.stdoutCommandResult));
    expect(transportValuesEqual(fixture.receiptCommandResult, fixture.stdoutCommandResult)).toBe(true);
  });
  it('rejects a changed value, missing key, or reordered array', () => {
    const changed = structuredClone(fixture.stdoutCommandResult);
    changed.value.candidate.sha256 = '0'.repeat(64);
    expect(transportValuesEqual(fixture.receiptCommandResult, changed)).toBe(false);
    delete changed.value.candidate;
    expect(transportValuesEqual(fixture.receiptCommandResult, changed)).toBe(false);
    expect(transportValuesEqual([1, 2], [2, 1])).toBe(false);
  });
});
