import { createHash } from 'node:crypto';

/**
 * Deterministic research-layout pin-label normalization.
 *
 * The native-MR layout generator labels every net it routes on the M1 pin-label layer, including internal
 * nets of multi-stage cells (for example the `net_1` node between two inverters in a buffer). KLayout LVS
 * treats every label on that layer as an external port, so a buffer/nand2 layout exposes a fifth port and the
 * platform PV named-port binding correctly fails. This normalization removes exactly those labels that are not
 * declared top-level ports of the netlist; geometry (boundaries, paths, references) is untouched. The removed
 * labels and both hashes are reported so the evidence chain stays explicit.
 */
export interface PinLabelNormalizationReport {
  schemaVersion: 'acg.pin-label-normalization.v1';
  originalGdsSha256: string;
  normalizedGdsSha256: string;
  pinLayer: number;
  pinTexttype: number;
  ports: string[];
  droppedLabels: string[];
  geometryUnchanged: true;
}

const sha = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const TEXT = 12, STRING = 25, TEXTTYPE = 22, LAYER = 13, ENDEL = 17;

export function normalizePinLabels(gds: Buffer, ports: readonly string[], pinLayer = 68, pinTexttype = 5): { bytes: Buffer; report: PinLabelNormalizationReport } {
  const declared = new Set(ports);
  const kept: Buffer[] = [];
  const element: Buffer[] = [];
  const dropped: string[] = [];
  let pos = 0;
  while (pos < gds.length) {
    if (pos + 4 > gds.length) throw new Error('truncated GDS record');
    const size = gds.readUInt16BE(pos);
    const kind = gds.readUInt8(pos + 2);
    if (size < 4 || pos + size > gds.length) throw new Error('invalid GDS record length');
    const record = gds.subarray(pos, pos + size);
    element.push(record);
    pos += size;
    if (kind !== ENDEL) continue;
    let layer: number | undefined, texttype: number | undefined, text: string | undefined, isText = false;
    for (const raw of element) {
      const recordKind = raw.readUInt8(2);
      const payload = raw.subarray(4);
      if (recordKind === TEXT) isText = true;
      else if (recordKind === LAYER && payload.length >= 2) layer = payload.readInt16BE(0);
      else if (recordKind === TEXTTYPE && payload.length >= 2) texttype = payload.readInt16BE(0);
      else if (recordKind === STRING) text = payload.toString('latin1').replace(/\0+$/, '');
    }
    if (isText && layer === pinLayer && texttype === pinTexttype && text !== undefined && !declared.has(text)) dropped.push(text);
    else kept.push(...element);
    element.length = 0;
  }
  kept.push(...element);
  const bytes = Buffer.concat(kept);
  return {
    bytes,
    report: {
      schemaVersion: 'acg.pin-label-normalization.v1',
      originalGdsSha256: sha(gds),
      normalizedGdsSha256: sha(bytes),
      pinLayer, pinTexttype, ports: [...ports], droppedLabels: dropped, geometryUnchanged: true,
    },
  };
}

/** Ports of the first `.subckt` declaration (order preserved; the pin count matches the netlist line). */
export function netlistPorts(netlist: string): string[] {
  for (const raw of netlist.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line.toLowerCase().startsWith('.subckt')) continue;
    const words = line.split(/\s+/);
    if (words.length < 3) throw new Error('subckt without ports');
    return words.slice(2);
  }
  throw new Error('netlist lacks a .subckt declaration');
}
