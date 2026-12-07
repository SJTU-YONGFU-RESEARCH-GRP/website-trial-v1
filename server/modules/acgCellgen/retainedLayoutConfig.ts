import { validNfetVth0Scale } from './contracts.ts';
import fs from 'node:fs/promises';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { verifiedFile, verifyPexFence, type ContainerStorage } from './diagnosticConfig.ts';
import type { GenerationSource } from './generationInputs.ts';

const exec = promisify(execFile);
type Ref = { path: string; sha256: string };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const hex = (value: unknown): value is string => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);

/** Declared retained cell classes that share the retained-layout diagnostic runtime. */
export const RETAINED_LAYOUT_CLASSES = ['static-tie', 'transparent-latch', 'sequential', 'combinational'] as const;
export type RetainedLayoutClass = typeof RETAINED_LAYOUT_CLASSES[number];
/** Class-specific characterization producer runtime key. */
export const RETAINED_LAYOUT_PRODUCER_KEY: Readonly<Record<RetainedLayoutClass, 'charBridge' | 'staticChar' | 'latchProducer' | 'sequentialProducer'>> = {
  combinational: 'charBridge',
  'static-tie': 'staticChar',
  'transparent-latch': 'latchProducer',
  sequential: 'sequentialProducer',
};
const BASE_RUNTIME_KEYS = ['bridgeTemplate', 'charBridge', 'charInterpreter', 'charInventory', 'pexDriver', 'pexInterpreter', 'pexInventory', 'pexTemplate', 'ppaCharacterize', 'processFenceEvidence', 'runtimeVerifier', 'scanLibchar'] as const;
const OPTIONAL_PRODUCER_KEYS = ['staticChar', 'latchProducer', 'sequentialProducer'] as const;

export type RetainedLayoutCell = {
  master: string; subckt: string; height: 7 | 9; charCategory: RetainedLayoutClass;
  netlist: Ref; gds: Ref; lef: Ref; lefEvidence: Ref; pv: Ref; pex: Ref; extractionEvidence: Ref; liberty: Ref | null;
};
export type RetainedLayoutConfig = {
  configSha256: string;
  imageId: string;
  imageDigest: string;
  containerStorage: ContainerStorage;
  pdkRoot: string;
  pdkInventory: Ref;
  nativeProfile: Ref;
  referenceScale: number;
  substrate: string;
  assets: Record<string, GenerationSource>;
  charRuntime: {
    pexInventory: Ref; charInventory: Ref; runtimeVerifier: Ref; pexTemplate: Ref; bridgeTemplate: Ref;
    pexDriver: Ref; charBridge: Ref; scanLibchar: Ref; ppaCharacterize: Ref; processFenceEvidence: Ref;
    coordinateGeometryAudit?: Ref;
    coordinateSequentialProducers?: Partial<Record<string, Ref>>;
    coordinateTemplates?: Partial<Record<string, Ref>>;
    staticChar?: Ref; latchProducer?: Ref; sequentialProducer?: Ref;
    pexInterpreter: string; charInterpreter: string;
  };
  cell: RetainedLayoutCell;
  layoutGeneration: { producer: Ref; request: Ref };
  provenance: Ref;
  limitations: string[];
};

/**
 * Validate the class-specific characterization request template. The runtime dispatches by the declared
 * producer, so the template schema must match the declared class exactly.
 */
function verifyCharacterizationTemplate(charCategory: RetainedLayoutClass, master: string, subckt: string, bridge: unknown): void {
  if (!object(bridge)) throw new Error('Invalid retained layout characterization request template');
  if (charCategory === 'transparent-latch') {
    if (bridge.schemaVersion !== 'acg.latch-producer-request.v1' || bridge.cellName !== master) throw new Error('Invalid latch characterization request template');
    return;
  }
  if (charCategory === 'sequential') {
    if (bridge.schemaVersion !== 'acg.dff-producer-request.v1') throw new Error('Invalid sequential characterization request template');
    const cellName = typeof bridge.cellName === 'string' ? bridge.cellName : undefined;
    const requestMaster = typeof bridge.master === 'string' ? bridge.master : undefined;
    if (cellName !== master && cellName !== subckt) throw new Error('Sequential characterization request cell differs');
    if (requestMaster !== undefined && requestMaster !== master) throw new Error('Sequential characterization request master differs');
    if (bridge.function !== 'DFF_RESET' && bridge.function !== 'DFF_SET') throw new Error('Sequential characterization request function differs');
    return;
  }
  const scan = object(bridge.scanLibcharConfig) ? bridge.scanLibcharConfig : undefined;
  const cells = scan && Array.isArray(scan.cells) ? scan.cells : undefined;
  const cell = cells && cells.length === 1 && object(cells[0]) ? cells[0] as Record<string, unknown> : undefined;
  if (charCategory === 'combinational') {
    if (bridge.schemaVersion !== 'acg.char-bridge.v1' || !cell || cell.name !== subckt
        || !Array.isArray(cell.inputs) || !cell.inputs.length || !object(cell.truthTable))
      throw new Error('Invalid retained combinational bridge template');
    return;
  }
  if (bridge.schemaVersion !== 'acg.static-char.v1' || !cell || !Array.isArray(cell.inputs) || cell.inputs.length !== 0 || (cell.name !== master && cell.name !== subckt)) throw new Error('Invalid static-tie characterization request template');
}

/** A routed latch can use the platform TT entry while the DFF reference has a dedicated wrapper. */
async function verifyRoutedLatchModel(
  proof: { platformManifest: Ref; timing: Ref; modelEntry: Ref; extractedNetlist: Ref },
  scale: string, assets: Record<string, GenerationSource>,
): Promise<void> {
  const manifest = JSON.parse((await verifiedFile(proof.platformManifest)).toString());
  const inventory = JSON.parse((await verifiedFile(assets.modelInventory)).toString());
  if (manifest.schemaVersion !== 'acg.sky130.nfet-vth0-variant.v1' || manifest.scale !== scale ||
      manifest.sourceInventorySha256 !== assets.modelInventory.sha256 || manifest.writerSha256 !== assets.modelVariant.sha256 ||
      !Array.isArray(manifest.files) || !Array.isArray(inventory.files) || manifest.files.length !== inventory.files.length)
    throw new Error('Routed latch model inventory differs');
  const sources = new Map<string, string>(inventory.files.map((file: Ref) => [file.path, file.sha256]));
  const records = [];
  const entryName = path.basename(assets.modelEntry.path);
  if (path.basename(proof.modelEntry.path) !== entryName || proof.modelEntry.sha256 !== assets.modelEntry.sha256)
    throw new Error('Routed latch platform entry differs');
  for (const file of manifest.files) {
    if (typeof file.path !== 'string' || path.isAbsolute(file.path) || file.path.split('/').some((part: string) => !part || part === '.' || part === '..') ||
        !hex(file.sourceSha256) || !hex(file.sha256) || sources.get(file.path) !== file.sourceSha256 ||
        (file.path === entryName && file.sha256 !== proof.modelEntry.sha256))
      throw new Error('Routed latch model file differs');
    sources.delete(file.path);
    await verifiedFile({path: path.join(path.dirname(proof.modelEntry.path), file.path), sha256: file.sha256});
    records.push({path: file.path, sha256: file.sha256, sourceSha256: file.sourceSha256});
  }
  if (sources.size || !records.some(file => file.path === entryName) ||
      createHash('sha256').update(JSON.stringify(records)).digest('hex') !== manifest.closureSha256)
    throw new Error('Routed latch model closure differs');
  const timing = JSON.parse((await verifiedFile(proof.timing)).toString());
  const sweep = JSON.parse((await verifiedFile(timing.sweep)).toString());
  if (sweep.model?.sha256 !== proof.platformManifest.sha256 || sweep.extracted?.sha256 !== proof.extractedNetlist.sha256 ||
      (await verifiedFile(timing.modelWrapper)).toString() !== `.lib "${proof.modelEntry.path}" tt\n` ||
      !Array.isArray(timing.runs) || timing.runs.length !== 8)
    throw new Error('Routed latch timing model differs');
  const expected = [timing.modelWrapper.path, proof.extractedNetlist.path].sort();
  for (const run of timing.runs) {
    for (const key of ['direct.cir', 'libcharx.cir']) {
      const deck = (await verifiedFile(run[key])).toString();
      const includes = [...deck.matchAll(/^\s*\.include\s+"([^"]+)"\s*$/gim)].map(match => match[1]).sort();
      if (includes.length !== 2 || includes.some((name,i) => name !== expected[i]))
        throw new Error('Routed latch timing deck inputs differ');
    }
  }
}

/**
 * Load the declared retained-layout diagnostic configuration (declared cells of the static-tie,
 * transparent-latch and sequential classes). The configuration carries the same image/asset/characterization
 * toolchain bindings as native cells plus a declared cell description and the declared generation producer; it
 * never claims native synthesis. The class-specific `charRuntime` producer key must match the cell class.
 */
export async function loadAcgRetainedLayoutConfig(config: Ref, podmanPath: string): Promise<RetainedLayoutConfig> {
  if (!path.isAbsolute(podmanPath) || await fs.realpath(podmanPath) !== podmanPath) throw new Error('Podman must be an administrator-configured canonical executable');
  const json: unknown = JSON.parse((await verifiedFile(config)).toString('utf8'));
  if (!object(json) || json.schemaVersion !== 'acg.retained-layout-config.v1' || json.status !== 'diagnostic-ineligible' || json.publicRuntimeEnabled !== false || !hex(json.imageId) || !hex(json.imageDigest)) throw new Error('Invalid retained layout configuration');
  const containerStorage = json.containerStorage as ContainerStorage;
  for (const name of ['graphRoot', 'runRoot', 'xdgRuntimeDir'] as const) {
    const value = containerStorage?.[name];
    if (typeof value !== 'string' || !path.isAbsolute(value) || await fs.realpath(value) !== value || !(await fs.stat(value)).isDirectory()) throw new Error('Invalid pinned container storage path');
  }
  if (typeof json.pdkRoot !== 'string' || !path.isAbsolute(json.pdkRoot) || await fs.realpath(json.pdkRoot) !== json.pdkRoot) throw new Error('Invalid PDK root');
  const pdkInventory = json.pdkInventory as Ref; await verifiedFile(pdkInventory);

  const nativeProfile = json.nativeProfile as Ref;
  const profile: unknown = JSON.parse((await verifiedFile(nativeProfile)).toString('utf8'));
  if (!object(profile) || profile.schemaVersion !== 'acg.retained-layout-profile.v1' || profile.profile !== 'sky130-legacy' || typeof profile.referenceScale !== 'number' || !Number.isFinite(profile.referenceScale) || profile.referenceScale <= 0 || typeof profile.substrate !== 'string' || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(profile.substrate)) throw new Error('Invalid retained layout physical profile');

  if (!object(json.assets)) throw new Error('Invalid retained layout assets');
  const assets: Record<string, GenerationSource> = {};
  for (const name of ['modelVariant', 'modelInventory', 'modelEntry', 'lefWriter', 'lefLayerMap', 'lefProfile', 'pvDriver', 'pvTopCheck', 'pvFeolDeck', 'pdkDrcDeck', 'pdkLvsDeck', 'pexDriver', 'charBridge']) {
    const ref = json.assets[name] as Ref; await verifiedFile(ref); assets[name] = ref;
  }
  for (const name of ['pvReference', 'pvMappingEvidence', 'pvParallelLvsDeck', 'lefCompositeBoundary']) if (json.assets[name]) { const ref = json.assets[name] as Ref; await verifiedFile(ref); assets[name] = ref; }

  const cellRaw = json.cell;
  if (!object(cellRaw)) throw new Error('Invalid retained layout cell');
  const cell: RetainedLayoutCell = {
    master: String(cellRaw.master), subckt: String(cellRaw.subckt), height: cellRaw.height as 7 | 9,
    charCategory: cellRaw.charCategory as RetainedLayoutClass,
    netlist: cellRaw.netlist as Ref, gds: cellRaw.gds as Ref, lef: cellRaw.lef as Ref, lefEvidence: cellRaw.lefEvidence as Ref,
    pv: cellRaw.pv as Ref, pex: cellRaw.pex as Ref, extractionEvidence: cellRaw.extractionEvidence as Ref, liberty: (cellRaw.liberty as Ref | null) ?? null,
  };
  if (!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(cell.master) || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(cell.subckt) || ![7, 9].includes(cell.height) || !(RETAINED_LAYOUT_CLASSES as readonly string[]).includes(cell.charCategory)) throw new Error('Invalid retained layout cell identity');
  for (const name of ['netlist', 'gds', 'lef', 'lefEvidence', 'pv', 'pex', 'extractionEvidence'] as const) await verifiedFile(cell[name]);
  if (cell.liberty) await verifiedFile(cell.liberty);
  const netlistText = (await verifiedFile(cell.netlist)).toString('utf8');
  if (!new RegExp(`^\\s*\\.subckt\\s+${cell.subckt.replace(/[$]/g, '\\$&')}(\\s|$)`, 'im').test(netlistText)) throw new Error('Retained layout netlist does not declare the subckt');
  if (!object(profile.cell) || (profile.cell as Record<string, unknown>).master !== cell.master || (profile.cell as Record<string, unknown>).subckt !== cell.subckt || (profile.cell as Record<string, unknown>).height !== cell.height || (profile.cell as Record<string, unknown>).charCategory !== cell.charCategory) throw new Error('Retained layout profile cell differs');
  const profileSources = profile.sourceHashes as Record<string, unknown> | undefined;
  if (!object(profileSources)) throw new Error('Retained layout profile lacks source hashes');
  for (const name of ['netlist', 'gds', 'lef', 'lefEvidence', 'pv', 'pex', 'extractionEvidence'] as const) if (profileSources[name] !== cell[name].sha256) throw new Error('Retained layout profile source differs: ' + name);

  const provenancValue = json.provenance as Ref; const provenanceBytes = await verifiedFile(provenancValue);
  const layoutRaw = json.layoutGeneration;
  if (!object(layoutRaw) || Object.keys(layoutRaw).sort().join(',') !== 'producer,request') throw new Error('Invalid declared layout generation binding');
  const producer = layoutRaw.producer as Ref, request = layoutRaw.request as Ref;
  await verifiedFile(producer);
  const requestBytes = await verifiedFile(request);
  const requestValue: unknown = JSON.parse(requestBytes.toString('utf8'));
  if (!object(requestValue) || requestValue.schemaVersion !== 'acg.retained-layout-generation.v1' || !object(requestValue.cell) || !object(requestValue.request)) throw new Error('Invalid declared layout generation request');
  const requested = requestValue.cell as Record<string, unknown>;
  if (requested.master !== cell.master || requested.subckt !== cell.subckt) throw new Error('Declared layout request cell differs');
  for (const name of ['netlist', 'gds', 'lef', 'lefEvidence', 'pv', 'pex', 'extractionEvidence'] as const) {
    const actual = requested[name] as Ref | undefined;
    if (!actual || actual.path !== cell[name].path || actual.sha256 !== cell[name].sha256) throw new Error(`Declared layout request ${name} differs`);
  }
  if (profileSources.gds !== cell.gds.sha256) throw new Error('Declared layout profile gds differs');

  const runtimeRaw = json.charRuntime;
  if (!object(runtimeRaw) || !BASE_RUNTIME_KEYS.every((key) => Object.hasOwn(runtimeRaw, key)) || Object.keys(runtimeRaw).some((key) => !(BASE_RUNTIME_KEYS as readonly string[]).includes(key) && !(OPTIONAL_PRODUCER_KEYS as readonly string[]).includes(key) && key !== 'coordinateSequentialProducers' && key !== 'coordinateTemplates' && key !== 'coordinateGeometryAudit')) throw new Error('Invalid retained layout characterization configuration');
  const charRuntime = runtimeRaw as unknown as RetainedLayoutConfig['charRuntime'];
  if (runtimeRaw.coordinateSequentialProducers !== undefined) {
    const producers = runtimeRaw.coordinateSequentialProducers;
    if (cell.charCategory !== 'sequential' || !object(producers) || !object(runtimeRaw.coordinateTemplates))
      throw new Error('Coordinate-specific DFF producers require measured DFF templates');
    for (const [scale, producer] of Object.entries(producers)) {
      if (!Object.hasOwn(runtimeRaw.coordinateTemplates, scale)) throw new Error('DFF producer lacks a measured coordinate');
      await verifiedFile(producer as Ref);
    }
  }
  if (runtimeRaw.coordinateTemplates !== undefined) {
    const templates = runtimeRaw.coordinateTemplates;
    if ((cell.charCategory !== 'sequential' && cell.charCategory !== 'transparent-latch') || !object(templates)) throw new Error('Invalid measured coordinate templates');
    for (const [scale, reference] of Object.entries(templates)) {
      if (!validNfetVth0Scale(Number(scale)) || String(Number(scale)) !== scale || scale === '1') throw new Error('Invalid characterization coordinate');
      const request = JSON.parse((await verifiedFile(reference as Ref)).toString('utf8'));
      verifyCharacterizationTemplate(cell.charCategory, cell.master, cell.subckt, request);
      if (request.sourceProvenance?.thresholdVariant?.scale !== scale) throw new Error('Measured request threshold differs');
      if (cell.charCategory === 'transparent-latch') {
        const proof = request.sourceProvenance.latchMeasurements;
        if (!proof || proof.scale !== scale || proof.platformManifest?.sha256 !== request.sourceProvenance.thresholdVariant.platformManifest?.sha256
            || proof.timing?.sha256 !== request.timing?.sha256 || proof.extractedNetlist?.sha256 !== cell.pex.sha256
            || request.gds?.sha256 !== cell.gds.sha256 || request.extractedNetlist?.sha256 !== cell.pex.sha256
            || proof.leakageStates !== 6 || proof.timingDecks !== 16 || proof.leakageDecks !== 18)
          throw new Error('Measured latch request differs from the extracted cell or threshold');
        const reference = JSON.parse((await verifiedFile(proof.modelRequest)).toString('utf8'));
        if (reference.sourceProvenance?.thresholdVariant?.platformManifest?.sha256 !== proof.platformManifest.sha256)
          throw new Error('Measured latch threshold model differs');
        if (reference.modelEntry?.sha256 !== proof.modelEntry?.sha256) {
          await verifiedFile(reference.modelEntry);
          await verifyRoutedLatchModel(proof, scale, assets);
        }
      }
      if (cell.charCategory === 'sequential') {
        if (request.gds?.sha256 !== cell.gds.sha256) {
          if (!charRuntime.coordinateGeometryAudit || request.netlist?.sha256 !== cell.netlist.sha256) throw new Error('Measured DFF request physical sources differ');
          await verifiedFile(request.gds);
          const audit = JSON.parse((await verifiedFile(charRuntime.coordinateGeometryAudit)).toString('utf8'));
          verifyMeasuredRowGeometry(audit, request.gds.sha256, cell.gds.sha256);
        }
        if (request.extractedNetlist?.sha256 !== cell.pex.sha256
            || !Array.isArray(request.models) || !request.models.length)
          throw new Error('Measured DFF request physical sources differ');
        const timing = JSON.parse((await verifiedFile(request.timingEvidence)).toString('utf8'));
        const leakage = JSON.parse((await verifiedFile(request.leakageEvidence)).toString('utf8'));
        if (!object(timing.modelFiles) || Object.keys(timing.modelFiles).length !== request.models.length
            || !Array.isArray(leakage.models) || leakage.models.length !== request.models.length
            || leakage.modelEntry?.sha256 !== request.modelEntry?.sha256
            || !request.models.every((model: Ref, index: number) => timing.modelFiles[model.path] === model.sha256
                && leakage.models[index]?.path === model.path && leakage.models[index]?.sha256 === model.sha256))
          throw new Error('DFF timing and leakage evidence must use the selected model closure');
      }
    }
  }
  const expectedProducerKey = RETAINED_LAYOUT_PRODUCER_KEY[cell.charCategory];
  const declaredProducer = charRuntime[expectedProducerKey];
  if (!declaredProducer) throw new Error('Retained layout characterization requires the declared ' + expectedProducerKey + ' producer');
  for (const key of OPTIONAL_PRODUCER_KEYS) if (key !== expectedProducerKey && charRuntime[key]) throw new Error('Retained layout characterization producer does not match the cell class: ' + key);
  for (const key of ['pexInventory', 'charInventory', 'runtimeVerifier', 'pexTemplate', 'bridgeTemplate', 'pexDriver', 'charBridge', 'scanLibchar', 'ppaCharacterize', 'processFenceEvidence'] as const) await verifiedFile(charRuntime[key]);
  await verifiedFile(declaredProducer);
  await verifyPexFence(charRuntime.processFenceEvidence, charRuntime.pexDriver);
  for (const key of ['pexInterpreter', 'charInterpreter'] as const) if (typeof charRuntime[key] !== 'string' || !path.isAbsolute(charRuntime[key])) throw new Error('Invalid characterization interpreter');
  verifyCharacterizationTemplate(cell.charCategory, cell.master, cell.subckt, JSON.parse((await verifiedFile(charRuntime.bridgeTemplate)).toString('utf8')));

  const inspection: unknown = JSON.parse((await verifiedFile(json.imageInspection as Ref)).toString('utf8'));
  if (!Array.isArray(inspection) || inspection.length !== 1 || inspection[0]?.Id !== json.imageId || inspection[0]?.Digest !== `sha256:${json.imageDigest}`) throw new Error('Image inspection receipt differs');
  const actual = JSON.parse((await exec(podmanPath, ['--root', containerStorage.graphRoot, '--runroot', containerStorage.runRoot, 'image', 'inspect', `sha256:${json.imageId}`], { timeout: 10000, maxBuffer: 1024 * 1024, env: { PATH: '/usr/local/bin:/usr/bin:/bin', HOME: '/tmp', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8', XDG_RUNTIME_DIR: containerStorage.xdgRuntimeDir } })).stdout) as unknown;
  if (!Array.isArray(actual) || actual.length !== 1 || actual[0]?.Id !== json.imageId || actual[0]?.Digest !== `sha256:${json.imageDigest}`) throw new Error('Local image differs from frozen receipt');

  if (!Array.isArray(json.limitations) || !json.limitations.length || json.limitations.some((value) => typeof value !== 'string' || !value.trim())) throw new Error('Invalid retained layout limitations');
  void provenanceBytes;
  return {
    configSha256: config.sha256, imageId: json.imageId, imageDigest: json.imageDigest, containerStorage, pdkRoot: json.pdkRoot,
    pdkInventory, nativeProfile, referenceScale: profile.referenceScale as number, substrate: profile.substrate,
    assets, charRuntime, cell, layoutGeneration: { producer, request }, provenance: provenancValue, limitations: json.limitations as string[],
  };
}

export function verifyMeasuredRowGeometry(audit: unknown, source: string, published: string): void {
  const layers = object(audit) ? audit.layers : undefined;
  if (!object(audit) || !hex(source) || !hex(published) || audit.schemaVersion !== 'acg.sky130-row-geometry-equivalence.v1'
      || !object(audit.source) || audit.source.sha256 !== source || !object(audit.published) || audit.published.sha256 !== published || !object(layers)
      || !['64/20', '65/20', '66/20', '68/20'].every(layer => Object.hasOwn(layers, layer))
      || !Object.entries(layers).every(([layer,row]) => object(row) && row.labelsMatch === true
          && (row.xorEmpty === true || layer === '235/4')))
    throw new Error('Measured DFF row geometry audit differs');
}
