import { createHash } from "node:crypto";
import { mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, expect, it } from "vitest";
import {
  buildCandidateCharacterizationRegistry,
  type WorkflowCharacterizationAuthority,
} from "../../server/modules/acgCellgen/candidateCharacterizationRegistry.ts";
import type { CandidateWorkflowInputs } from "../../server/modules/acgCellgen/candidateWorkflowInputs.ts";

const scripts = fileURLToPath(new URL("../../scripts/", import.meta.url));
const condition = { processCorner: "TT", temperatureC: 25, vddV: 1.8, vssV: 0 };
const selection: CandidateWorkflowInputs = {
  schemaVersion: "acg.candidate-workflow-inputs.v1",
  ownerId: "fixture-owner", profile: "sky130-legacy",
  variables: { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 },
  imageDigest: "a".repeat(64), nativeProfileSha256: null, cells: [], diagnostic: true, qualified: false,
};
const roots: string[] = [];
afterEach(async () => { await Promise.all(roots.splice(0).map(root => rm(root, { recursive: true, force: true }))); });

async function ref(file: string) {
  return { path: file, sha256: createHash("sha256").update(await readFile(file)).digest("hex") };
}

async function fixture() {
  const root = await mkdtemp(path.join(await realpath(tmpdir()), "acg-official-registry-"));
  roots.push(root);
  async function save(name: string, data: string) {
    const file = path.join(root, name);
    await writeFile(file, data);
    return ref(file);
  }
  const selectedLiberty = await save("official.lib", 'library(official) { voltage_unit : "1V"; cell(OFFICIAL) { area : 1; } }\n');
  const parserSources: WorkflowCharacterizationAuthority["parserSources"] = {
    measuredCharacterization: await ref(path.join(scripts, "acg_cellgen/measured_characterization_v1.py")),
    bridge: await ref(path.join(scripts, "acg_cellgen/char_bridge.py")),
    scanLibchar: await ref(path.join(scripts, "dtco/scan_libchar.py")),
  };
  const helper = await ref(path.join(scripts, "acg_cellgen/official_library_source_v1.py"));
  const inventory = await save("pdk.json", '{"version":"fixture"}\n');
  const officialBaselines = [{
    id: "official", kind: "official-library-provenance.v1", branch: "reference", selectedLiberty,
    expected: {
      sourceLiberty: selectedLiberty, condition,
      pdk: { provider: "sky130", version: "fixture", upstreamCommit: "a".repeat(40), inventory },
    },
  }];
  const registry = { schemaVersion: "acg.platform-workflow-characterization-registry.v1", records: [], officialBaselines };
  async function build(sources: WorkflowCharacterizationAuthority["parserSources"]) {
    const existingRegistry = await save("administrator.json", JSON.stringify({ ...registry, parserSources: sources }));
    return buildCandidateCharacterizationRegistry({
      selection, selectedLiberty, condition, authority: { processCorner: "TT", modelSection: "tt", parserSources: sources },
      outputRoot: path.join(root, "output"), active: () => true, existingRegistry,
    });
  }
  return { build, helper, parserSources, registry, selectedLiberty };
}

it("preserves administrator official baseline provenance with the pinned parser", async () => {
  const { build, helper, parserSources, registry } = await fixture();
  const sources = { ...parserSources, officialLibrary: helper };
  const result = await build(sources);
  const { workflowInputs, ...published } = JSON.parse(await readFile(result.registry.path, "utf8"));
  expect(workflowInputs).toEqual(result.workflowInputs);
  expect(await ref(workflowInputs.path)).toEqual(workflowInputs);
  expect(JSON.parse(await readFile(workflowInputs.path, "utf8"))).toEqual(selection);
  expect(published).toEqual({ ...registry, parserSources: sources });
  expect(result.capability).toBeNull();
});

it("requires the fixed parser and its pinned bytes before retaining official baselines", async () => {
  const { build, helper, parserSources, selectedLiberty } = await fixture();
  await expect(build(parserSources)).rejects.toThrow("Official library authority is not configured");
  await expect(build({ ...parserSources, officialLibrary: selectedLiberty }))
    .rejects.toThrow("Official library parser is not installed");
  await expect(build({ ...parserSources, officialLibrary: { ...helper, sha256: "0".repeat(64) } }))
    .rejects.toThrow("Administrator asset hash differs");
});
