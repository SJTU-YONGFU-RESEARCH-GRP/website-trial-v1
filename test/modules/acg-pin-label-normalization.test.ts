import { describe, expect, test } from 'vitest';
import { createHash } from 'node:crypto';
import { normalizePinLabels, netlistPorts } from '../../server/modules/acgCellgen/pinLabelNormalization.ts';

const record = (kind: number, payload = Buffer.alloc(0)): Buffer => {
  const header = Buffer.alloc(4);
  header.writeUInt16BE(4 + payload.length, 0);
  header.writeUInt8(kind, 2);
  header.writeUInt8(0, 3);
  return Buffer.concat([header, payload]);
};
const int16 = (value: number): Buffer => { const buffer = Buffer.alloc(2); buffer.writeInt16BE(value, 0); return buffer; };
const text = (value: string): Buffer => Buffer.concat([Buffer.from(value, 'latin1'), Buffer.alloc(1)]);

function gdsWithPinLabels(entries: Array<{ layer: number; texttype: number; value: string }>): Buffer {
  const parts: Buffer[] = [record(0, int16(600)), record(5), record(6, text('cell')), record(3, Buffer.alloc(8))];
  for (const entry of entries) {
    parts.push(record(12), record(13, int16(entry.layer)), record(22, int16(entry.texttype)), record(25, text(entry.value)), record(17));
  }
  parts.push(record(17), record(7), record(4));
  return Buffer.concat(parts);
}

describe('pin-label normalization', () => {
  test('drops only labels on the pin layer/texttype that are not declared ports', () => {
    const input = gdsWithPinLabels([
      { layer: 68, texttype: 5, value: 'A' },
      { layer: 68, texttype: 5, value: 'net_1' },
      { layer: 68, texttype: 5, value: 'Y' },
      { layer: 68, texttype: 251, value: 'annotation' },
      { layer: 66, texttype: 5, value: 'other-layer' },
    ]);
    const { bytes, report } = normalizePinLabels(input, ['A', 'Y']);
    expect(report.droppedLabels).toEqual(['net_1']);
    expect(report.geometryUnchanged).toBe(true);
    expect(report.originalGdsSha256).toBe(createHash('sha256').update(input).digest('hex'));
    expect(report.normalizedGdsSha256).toBe(createHash('sha256').update(bytes).digest('hex'));
    // TEXT + LAYER + TEXTTYPE + STRING + ENDEL records of the dropped element
    const text = bytes.toString('latin1');
    expect(text).not.toContain('net_1');
    expect(text).toContain('annotation');
  });

  test('is idempotent when every pin label is a declared port', () => {
    const input = gdsWithPinLabels([{ layer: 68, texttype: 5, value: 'A' }]);
    const { bytes, report } = normalizePinLabels(input, ['A']);
    expect(report.droppedLabels).toEqual([]);
    expect(bytes.equals(input)).toBe(true);
  });

  test('reads the declared ports from the first subckt line', () => {
    expect(netlistPorts('.subckt research_buf A VSS VDD Y\n.ends\n')).toEqual(['A', 'VSS', 'VDD', 'Y']);
    expect(() => netlistPorts('* no subckt')).toThrow(/subckt/);
  });
});
