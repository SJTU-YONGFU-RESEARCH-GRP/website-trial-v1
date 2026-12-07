import { createHash, randomUUID } from "node:crypto";
import { link, mkdir, open, realpath, unlink } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { AcgPairFile } from "../../../shared/contracts/acgPairedIbex.ts";
import { candidateLibertyProjection } from "./candidateAssembly.ts";
import type { CandidateWorkflowInputs } from "./candidateWorkflowInputs.ts";
import { verifyCharPvSummary } from "./charInputs.ts";
import { verifiedFile } from "./diagnosticConfig.ts";
import { verifyPairedAsset } from "./pairedPlan.ts";
import { canonical } from "./pairedReports.ts";

const parserFiles = {
  geometry: "research_workflow_physical_v1.py",
  gds: "common_gds_assembly.py",
  gdsInputs: "physical_bringup_prepare.py",
  resolver: "support_role_resolver.py",
} as const;

export interface WorkflowGeometryAuthority {
  officialGeometryReport?: AcgPairFile;
  supportReports?: AcgPairFile;
  parserSources: Record<keyof typeof parserFiles, AcgPairFile> & { officialLibrary?: AcgPairFile; supportMacro?: AcgPairFile; sourceFrame?: AcgPairFile; officialGeometry?: AcgPairFile; supportRows?: AcgPairFile; supportMembership?: AcgPairFile; supportReader?: AcgPairFile };
}

type WorkflowPhysicalCapability = { kind: "workflow-physical.v1"; records: string[] };
interface CandidateGeometryInput {
  selection: CandidateWorkflowInputs;
  selectedGds: AcgPairFile;
  selectedLef: AcgPairFile;
  selectedLiberty: AcgPairFile;
  authority: WorkflowGeometryAuthority;
  outputRoot: string;
  active: () => boolean;
  existingRegistry?: AcgPairFile;
}

const schemaVersion = "acg.platform-workflow-physical-registry.v1";
const scripts = fileURLToPath(new URL("../../../scripts/acg_cellgen/", import.meta.url));
const jsonLimit = 2 * 1024 * 1024;
const reportLimit = 16 * 1024 * 1024;
const hash = (bytes: Buffer | string) => createHash("sha256").update(bytes).digest("hex");
const object = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export async function verifyWorkflowGeometryAuthority(authority: WorkflowGeometryAuthority): Promise<void> {
  if (!object(authority) || Object.keys(authority).some(key => !["parserSources","supportReports","officialGeometryReport"].includes(key)) || !object(authority.parserSources)) {
    throw new Error("Invalid workflow geometry authority");
  }
  const expected = {
    ...parserFiles,
    ...(authority.officialGeometryReport ? { officialGeometry: "m02_official_geometry_source.py" } : {}),
    ...(authority.supportReports ? { supportRows: "m02_support_row_sources.py", supportMembership: "m02_support_candidate_membership.py", supportReader: "m02_support_report_readback.py" } : {}),
    ...(Object.hasOwn(authority.parserSources, "sourceFrame") ? { sourceFrame: "m02_align_candidate_frames.py" } : {}),
    ...(Object.hasOwn(authority.parserSources, "officialLibrary") ? { officialLibrary: "official_library_source_v1.py" } : {}),
    ...(Object.hasOwn(authority.parserSources, "supportMacro") ? { supportMacro: "m02_support_macro_equivalence.py" } : {}),
  };
  if (Object.keys(authority.parserSources).sort().join(",") !== Object.keys(expected).sort().join(",")) {
    throw new Error("Invalid workflow geometry parser inventory");
  }
  if (authority.officialGeometryReport) await verifiedFile(authority.officialGeometryReport, jsonLimit);
  if (authority.supportReports) await verifiedFile(authority.supportReports, jsonLimit);
  for (const [key, filename] of Object.entries(expected)) {
    const source = authority.parserSources[key as keyof WorkflowGeometryAuthority["parserSources"]];
    if (!object(source) || Object.keys(source).sort().join(",") !== "path,sha256" ||
        source.path !== path.join(scripts, filename)) {
      throw new Error("Workflow geometry parser source is not installed");
    }
    await verifiedFile(source);
  }
}

async function publish(root: string, name: string, value: unknown, active: () => boolean): Promise<AcgPairFile> {
  const bytes = Buffer.from(canonical(value) + "\n");
  if (bytes.length > jsonLimit) throw new Error("Workflow geometry registry document exceeds the parser limit");
  const sha256 = hash(bytes);
  const ref = { path: path.join(root, name + "-" + sha256 + ".json"), sha256 };
  const temporary = path.join(root, ".geometry-registry-" + randomUUID());

  const file = await open(temporary, "wx", 0o600);
  try {
    try {
      await file.writeFile(bytes);
      await file.sync();
    } finally {
      await file.close();
    }
    if (!active()) throw new Error("Qualification fence lost");
    try {
      await link(temporary, ref.path);
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
    }
    const directory = await open(root, "r");
    try {
      await directory.sync();
    } finally {
      await directory.close();
    }
    await verifiedFile(ref, jsonLimit);
    if (!active()) throw new Error("Qualification fence lost");
    return ref;
  } finally {
    await unlink(temporary);
  }
}

/** Builds records from the authenticated server selection. Admission replays selected geometry and DRC XML. */
export async function buildCandidateGeometryRegistry(input: CandidateGeometryInput): Promise<{
  registry: AcgPairFile;
  workflowInputs: AcgPairFile;
  capability: WorkflowPhysicalCapability | null;
  referenceCapability?: WorkflowPhysicalCapability;
  missingWorkflowIds: string[];
}> {
  const { selection, selectedGds, selectedLef, selectedLiberty, authority, outputRoot, active } = input;
  if (!active()) throw new Error("Qualification fence lost");
  await verifyWorkflowGeometryAuthority(authority);
  if (!path.isAbsolute(outputRoot)) throw new Error("Workflow geometry output root must be absolute");
  await mkdir(outputRoot, { recursive: true, mode: 0o700 });
  if (await realpath(outputRoot) !== outputRoot) throw new Error("Workflow geometry output root must be canonical");

  const retained = new Map<string, () => Promise<unknown>>();
  const verifyAsset = async (ref: AcgPairFile) => {
    const key = canonical(ref);
    if (retained.has(key)) return;
    await verifyPairedAsset(ref);
    retained.set(key, () => verifyPairedAsset(ref));
  };
  const read = async (ref: AcgPairFile, limit: number) => {
    const bytes = await verifiedFile(ref, limit);
    retained.set(canonical(ref), () => verifiedFile(ref, limit));
    return bytes;
  };
  for (const ref of [selectedGds, selectedLef, selectedLiberty]) await verifyAsset(ref);

  const records = new Map<string, Record<string, unknown>>();
  if (input.existingRegistry) {
    const json: unknown = JSON.parse((await read(input.existingRegistry, jsonLimit)).toString("utf8"));
    if (!object(json) || Object.keys(json).sort().join(",") !== "parserSources,records,schemaVersion" ||
        json.schemaVersion !== schemaVersion || canonical(json.parserSources) !== canonical(authority.parserSources) ||
        !Array.isArray(json.records)) {
      throw new Error("Existing administrator geometry registry differs");
    }
    for (const record of json.records) {
      if (!object(record) || typeof record.id !== "string" || !record.id || records.has(record.id)) {
        throw new Error("Duplicate or invalid administrator geometry record");
      }
      records.set(record.id, record);
    }
  }

  const workflowInputs = await publish(outputRoot, "geometry-workflows", selection, active);
  const ids = new Set<string>();
  if (authority.supportReports) {
    const binding = { kind: "scoped-support-pv.v1", branch: "treatment", selectedGds, selectedLef, selectedLiberty, expected: { report: authority.supportReports } };
    const id = "support-" + hash(canonical(binding));
    records.set(id, { ...binding, id });
    ids.add(id);
  }
  const referenceIds = new Set<string>();
  if (authority.officialGeometryReport) {
    const report = JSON.parse((await verifiedFile(authority.officialGeometryReport, jsonLimit)).toString("utf8"));
    const binding = { kind: "official-release-geometry.v1", branch: "reference", selectedGds, selectedLef: report.selectedLef,
      expected: { report: authority.officialGeometryReport } };
    const id = "official-geometry-" + hash(canonical(binding));
    records.set(id, { ...binding, id });
    referenceIds.add(id);
  }
  const missingWorkflowIds: string[] = [];
  const replaced = new Set(selection.cells.map(cell => cell.masterName));
  const official = [...records.values()].filter(record =>
    record.kind === "official-library-provenance.v1" && record.branch === "reference");
  if (official.length && !authority.parserSources.officialLibrary) throw new Error("Official library source parser is absent");
  const selectedCells = official.length ? (await candidateLibertyProjection(selectedLiberty)).cells : {};
  const pinOfficial = (branch: "reference" | "treatment", binding: Record<string, unknown>) => {
    const id = "official-" + branch + "-" + hash(canonical(binding));
    const record = { ...binding, id };
    const previous = records.get(id);
    if (previous && canonical(previous) !== canonical(record)) throw new Error("Official geometry record differs");
    records.set(id, record);
    return id;
  };
  for (const { id: _previousId, ...original } of official) {
    const expected = original.expected;
    if (!object(expected) || !Array.isArray(expected.masters) || !expected.masters.length ||
        !expected.masters.every(master => typeof master === "string" && master) ||
        new Set(expected.masters).size !== expected.masters.length) {
      throw new Error("Invalid administrator official master inventory");
    }
    if (!Array.isArray(expected.sourceGds) || !expected.sourceGds.length || !object(expected.pdk)) {
      throw new Error("Invalid administrator official source references");
    }
    const sourceRefs = [
      ...expected.sourceGds, expected.sourceLef, expected.sourceLiberty, expected.pdk.inventory,
      original.selectedLef, original.selectedLiberty,
    ] as AcgPairFile[];
    for (const ref of sourceRefs) await verifyAsset(ref);
    // Both branches consume the new common GDS. Reference keeps its administrator-pinned LEF and Liberty.
    referenceIds.add(pinOfficial("reference", { ...original, selectedGds }));

    const masters = expected.masters.filter(master => !replaced.has(master) && Object.hasOwn(selectedCells, master));
    if (!masters.length) continue;
    ids.add(pinOfficial("treatment", {
      ...original, branch: "treatment", selectedGds, selectedLef, selectedLiberty,
      expected: { ...expected, masters },
    }));
  }
  for (const cell of selection.cells) {
    const { generation, lefEvidence, pv: pvSummary, drcReports } = cell.evidence;
    for (const ref of [cell.gds, cell.lef, generation]) await verifyAsset(ref);
    const lef: unknown = JSON.parse((await read(lefEvidence, jsonLimit)).toString("utf8"));
    const pvBytes = await read(pvSummary, jsonLimit);
    for (const report of drcReports) await read(report, reportLimit);
    const pv: unknown = JSON.parse(pvBytes.toString("utf8"));
    if (!object(pv)) throw new Error("Invalid workflow PV summary");
    if (cell.identity.profile !== "sky130-legacy" || pv.schema_version !== 2) {
      missingWorkflowIds.push(cell.workflowId);
      continue;
    }

    if (!object(lef) || lef.schemaVersion !== "acg.lef.evidence.v1" || lef.topcell !== cell.masterName ||
        lef.subckt !== cell.identity.cellName || lef.netlistSha256 !== cell.identity.sourceHashes.netlist ||
        lef.manifestSha256 !== generation.sha256 || lef.gdsSha256 !== cell.gds.sha256 ||
        lef.lefSha256 !== cell.lef.sha256 || !object(lef.pinDirections) || !Object.keys(lef.pinDirections).length) {
      throw new Error("Workflow LEF producer binding differs");
    }
    verifyCharPvSummary(pvBytes, cell.gds.sha256, Object.keys(lef.pinDirections));
    if (pv.topcell !== cell.masterName || !object(pv.input_sha256) ||
        pv.input_sha256["/work/input/cell.gds"] !== cell.gds.sha256 || !object(pv.lvs) || pv.lvs.exit_code !== 0 ||
        !object(pv.drc) || !Array.isArray(pv.drc.decks) || drcReports.length !== 2) {
      throw new Error("Workflow PV topcell, GDS or DRC inventory differs");
    }

    const drcDeckSha256 = pv.drc.decks.map((deck: { deck_sha256: string; report_sha256: string }, index: number) => {
      if (deck.report_sha256 !== drcReports[index]?.sha256) throw new Error("Workflow PV report digest differs");
      return deck.deck_sha256;
    });
    const id = "workflow-" + cell.workflowId + "-" + hash(canonical({ workflowInputs, selectedGds, selectedLef }));
    const record = {
      id, kind: "workflow-pv", branch: "treatment", workflowInputs, workflowId: cell.workflowId, selectedGds, selectedLef,
      expected: {
        master: cell.masterName, sourceGds: cell.gds, sourceLef: cell.lef, lefEvidence, pvSummary, drcReports, drcDeckSha256,
      },
    };
    const previous = records.get(id);
    if (previous && canonical(previous) !== canonical(record)) throw new Error("Workflow geometry record differs");
    if (ids.has(id)) throw new Error("Duplicate workflow geometry record");
    records.set(id, record);
    ids.add(id);
  }

  for (const verify of retained.values()) await verify();
  await verifyWorkflowGeometryAuthority(authority);
  await verifiedFile(workflowInputs, jsonLimit);
  const registry = await publish(outputRoot, "geometry-registry", {
    schemaVersion, parserSources: authority.parserSources, records: [...records.values()],
  }, active);
  if (!active()) throw new Error("Qualification fence lost");
  return {
    registry, workflowInputs, capability: ids.size ? { kind: "workflow-physical.v1", records: [...ids] } : null,
    ...(referenceIds.size ? { referenceCapability: { kind: "workflow-physical.v1", records: [...referenceIds] } } : {}),
    missingWorkflowIds,
  };
}
