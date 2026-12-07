import path from 'node:path';
import type { AcgResearchDiagnostic, AcgResearchDiagnosticCatalogView } from '../../../shared/contracts/acgResearchDiagnostic.ts';
import { readBoundedPreviewFile } from '../dtco/previewRoutes.ts';
export interface DiagnosticRef { path: string; sha256: string; sizeBytes: number }
interface Entry { id: string; title: string; allowedOwnerIds: string[]; files: Record<string, DiagnosticRef> }
interface Catalog { schema: 'acg.research-diagnostic.catalog.v1'; entries: Entry[] }
const ports = ['D0','GATE_N0','Q0','D1','GATE_N1','Q1','VDD','VSS'];
const roles = ['gds','source-reference','pv-receipt','route-receipt','merge-audit','pv-summary','sky130A_mr','sky130A_feol','lvs-database','independent-review'] as const;
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const check = (x: unknown) => { if (!x) throw new Error('Diagnostic evidence unavailable'); };
const decode = (bytes: Buffer): any => JSON.parse(bytes.toString('utf8'));
export async function diagnosticBytes(ref: DiagnosticRef, role: string): Promise<Buffer> {
  check(ref && Number.isSafeInteger(ref.sizeBytes) && ref.sizeBytes > 0 && path.isAbsolute(ref.path) && /^[a-f0-9]{64}$/.test(ref.sha256));
  const cap = role === 'gds' || role === 'lvs-database' ? 16 * 1024 * 1024 : 2 * 1024 * 1024;
  return readBoundedPreviewFile(ref.path, cap, ref.sizeBytes, ref.sha256);
}
async function configured(): Promise<Catalog> {
  const filename = process.env.EDA_ACG_RESEARCH_DIAGNOSTICS_PATH, sha256 = process.env.EDA_ACG_RESEARCH_DIAGNOSTICS_SHA256;
  if (!filename || !sha256) return { schema: 'acg.research-diagnostic.catalog.v1', entries: [] };
  check(path.isAbsolute(filename) && /^[a-f0-9]{64}$/.test(sha256));
  const bytes = await readBoundedPreviewFile(filename, 256 * 1024, undefined, sha256);
  const catalog = decode(bytes) as Catalog;
  check(catalog.schema === 'acg.research-diagnostic.catalog.v1' && Array.isArray(catalog.entries) && catalog.entries.length <= 4);
  check(new Set(catalog.entries.map(x => x.id)).size === catalog.entries.length);
  return catalog;
}
export async function verifiedDiagnostic(entry: Entry): Promise<AcgResearchDiagnostic> {
  check(/^[a-z0-9][a-z0-9-]{0,79}$/.test(entry.id) && typeof entry.title === 'string' && entry.title.length <= 160);
  check(Array.isArray(entry.allowedOwnerIds) && entry.allowedOwnerIds.length > 0 && entry.allowedOwnerIds.every(x => typeof x === 'string' && x.length > 0));
  check(same(Object.keys(entry.files).sort(), [...roles].sort()));
  const bytes = new Map<string, Buffer>();
  for (const role of roles) bytes.set(role, await diagnosticBytes(entry.files[role]!, role));
  const pv = decode(bytes.get('pv-receipt')!), route = decode(bytes.get('route-receipt')!), merge = decode(bytes.get('merge-audit')!), summary = decode(bytes.get('pv-summary')!), review = decode(bytes.get('independent-review')!);
  for (const report of [pv,route,merge]) check(report.eligibleForPlacement === false && report.eligibleForFlow === false && report.admittedSymmetryX === false);
  check(pv.schema === 'research.latch.six-signal-route.pv-receipt.v1' && pv.status === 'SCOPED_ROUTED_PAIR_PV_PASS_PENDING_INDEPENDENT_XREF_REVIEW');
  check(route.schema === 'research.latch.six-signal-route.attempt.v1' && route.status === 'SIX_SIGNAL_ROUTE_GEOMETRY_READY_FOR_INDEPENDENT_PV');
  check(merge.schema === 'research.latch.actual-six-route-merge.v1' && merge.status === 'GEOMETRY_READY_FOR_INDEPENDENT_PV' && merge.sourceGeometryPreserved === true && merge.odbDefPerNetGeometryUnionsExact === true && merge.allActualSignalWireViaAndBTermUnionsIncluded === true);
  const gds = entry.files.gds!, reference = entry.files['source-reference']!;
  for (const value of [pv.candidate,route.candidate,merge.candidate]) check(value?.sha256 === gds.sha256);
  check(pv.sourceReference?.sha256 === reference.sha256 && route.mergeAudit?.sha256 === entry.files['merge-audit']!.sha256);
  check(pv.refs?.some((r: any) => r.sha256 === entry.files['pv-summary']!.sha256));
  check(summary.pdk === 'sky130' && summary.layout_topcell === 'research_latch_r0_mx_pair' && summary.gds_hash === `sha256:${gds.sha256}` && summary.source_netlist_hash === `sha256:${reference.sha256}` && summary.pass === true && summary.overall_status === 'PASS');
  const lvs = summary.lvs;
  check(lvs?.pass === true && lvs.status === 'PASS' && lvs.exit_code === 0 && lvs.gds_sha256 === gds.sha256 && lvs.reference_sha256 === reference.sha256);
  check(lvs.named_ports?.pass === true && same(lvs.named_ports.expected, ports) && ['missing','extra','disconnected'].every(k => same(lvs.named_ports[k], [])));
  check(lvs.pin_bindings?.pass === true && same(lvs.pin_bindings.mismatches, []) && same([...lvs.pin_bindings.pairs].sort(), ports.map(p => [p,p,'Match']).sort()));
  check(summary.drc?.pass === true && summary.drc.marker_count === 0 && summary.drc.gds_sha256 === gds.sha256 && summary.drc.decks?.length === 2);

  const deckHashes = ['6cbb73fc445eae75e7827a7eaa94d79dd107205dbef28b01c9a15685746919e2','efa5c6c99d43d7311219f4ca62e8ae27d726f816aa967941eac5dffe4d0b7f30'];
  const drc = ['sky130A_mr','sky130A_feol'].map((deck,i) => {
    const result = summary.drc.decks[i], xml = bytes.get(deck)!.toString('utf8');
    check(result.id === deck && result.status === 'PASS' && result.marker_count === 0 && result.deck_sha256 === deckHashes[i] && result.report_sha256 === entry.files[deck]!.sha256);
    check(xml.includes('<report-database>') && !/<!DOCTYPE|<!ENTITY|<item\b/.test(xml) && /<items\s*\/>|<items>\s*<\/items>/.test(xml));
    return { deck, markerCount: 0 as const, reportSha256: entry.files[deck]!.sha256 };
  });
  check(lvs.deck_sha256 === 'c872c2d0a0cdc2993be85ce71b152d05b2c37140dde9b436500e1abd23b7d7aa');
  check(review.schemaVersion === 'research.latch-six-route-independent-xref.v1' && review.status === 'PASS' && review.devicePairCount === 36 && same([...review.exactPinPairs].sort(), ports.map(p => [p,p,'Match']).sort()));
  for (const role of ['pv-receipt','lvs-database','sky130A_mr','sky130A_feol']) check(review.refs?.some((r:any) => r.sha256 === entry.files[role]!.sha256));
  check(same(Object.keys(merge.signalConnectivity).sort(), ports.slice(0,6).sort()));
  for (const signal of Object.values(merge.signalConnectivity) as any[]) check(signal.externalTerminalReached === true && signal.distinctFromOtherSignalAndPGComponents === true);
  const base = '/api/acg-cellgen/research-diagnostics/' + entry.id;
  return { id: entry.id, title: entry.title, scope: 'six-physical-signal-escapes', status: 'SCOPED_PHYSICAL_PASS', receiptSha256: entry.files['pv-receipt']!.sha256, gdsSha256: gds.sha256, sourceReferenceSha256: reference.sha256, signals: 6, drc, lvs: {ports,exactPinBindings:true,missing:0,extra:0,disconnected:0}, artifacts: roles.map(role => ({role,sha256:entry.files[role]!.sha256,sizeBytes:entry.files[role]!.sizeBytes,downloadUrl:base+'/artifacts/'+role})), previewUrl: base+'/preview', eligibleForPlacement:false,eligibleForFlow:false,admittedSymmetryX:false,scopeNotice:'Research diagnostic: two fixed latch instances and six physical signal escapes. Dual-deck DRC and exact eight-port LVS only; no functional circuit, PPA, library qualification or full-flow eligibility.' };
}
export async function researchDiagnostics(ownerId: string): Promise<AcgResearchDiagnosticCatalogView> {
  try {
    const entries: AcgResearchDiagnostic[] = [];
    for (const entry of (await configured()).entries) if (entry.allowedOwnerIds?.includes(ownerId)) entries.push(await verifiedDiagnostic(entry));
    return {available:entries.length > 0,entries};
  } catch { return {available:false,entries:[],reason:'Research diagnostic evidence unavailable or unverified'}; }
}
export async function researchDiagnosticFile(ownerId:string,id:string,role:string):Promise<{bytes:Buffer;view:AcgResearchDiagnostic}> {
  const entry = (await configured()).entries.find(x => x.id === id && x.allowedOwnerIds?.includes(ownerId));
  check(entry && roles.includes(role as typeof roles[number]));
  const view = await verifiedDiagnostic(entry!);
  return {bytes:await diagnosticBytes(entry!.files[role]!,role),view};
}
