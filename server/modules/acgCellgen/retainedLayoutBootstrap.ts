import { declaredCharTemplate } from './coordinateCharTemplate.ts';
import type { JsonObject, ModuleAdapterV1 } from '../../../shared/contracts/v1.ts';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import { moduleConfigurationHash } from '../dtco/preparedModuleJob.ts';
import { AcgCellRegistry } from './registry.ts';
import { AcgBridgeOutcomeService } from './bridgeOutcome.ts';
import { createAcgCellgenAdapters } from './adapters.ts';
import { AcgWorkflowRepository } from './workflowRepository.ts';
import { createAcgGenerationRuntime } from './generationRuntime.ts';
import { createAcgCharRuntime } from './charRuntime.ts';
import { createAcgPvRuntime } from './pvRuntime.ts';
import { buildPvInputs } from './pvInputs.ts';
import { createAcgLefRuntime } from './lefRuntime.ts';
import { buildLefInputs } from './lefInputs.ts';
import { createAcgModelVariantRuntime } from './modelVariantRuntime.ts';
import { buildModelVariantInputs } from './modelVariantInputs.ts';
import { loadAcgRetainedLayoutConfig, verifyMeasuredRowGeometry } from './retainedLayoutConfig.ts';
import { buildRetainedLayoutInputs } from './retainedLayoutGeneration.ts';
import { verifiedFile } from './diagnosticConfig.ts';
import { verifiedPipelineArtifact } from '../dtco/preparedModuleJob.ts';
import { verifyCharPvSummary } from './charInputs.ts';
import type { AcgCoordinatorRuntime } from './coordinator.ts';

/**
 * Create the diagnostic coordinator instance for a declared retained-layout cell.
 *
 * The generated layout is a declared retained physical design (no native MR synthesis); the LEF/PV/characterization
 * stages use the same administrator toolchain bindings as native cells, and the characterization stage dispatches the
 * versioned declared latch producer. Nothing here is qualification, Ibex, PPA or foundry signoff.
 */
export async function createConfiguredRetainedLayoutDiagnostic(repos: Repositories, storage: StorageService, override: { ref: { path: string; sha256: string }; authorize: (ownerId: string, jobId: string) => boolean }): Promise<{ adapters: ModuleAdapterV1[]; runtime: AcgCoordinatorRuntime }> {
  const load = () => loadAcgRetainedLayoutConfig(override.ref, '/usr/bin/podman');
  const config = await load();
  const repository = new AcgWorkflowRepository(repos), outcomes = new AcgBridgeOutcomeService(repos, storage, new AcgCellRegistry(repos.database, repos, storage));
  const authorize = override.authorize;
  const common = {
    imageId: config.imageId, imageDigest: config.imageDigest, containerStorage: config.containerStorage,
    nativeProfileSha256: config.nativeProfile.sha256, referenceScale: config.referenceScale, substrate: config.substrate,
    lefWriterPath: config.assets.lefWriter.path, modelVariantScriptPath: config.assets.modelVariant.path, pvScriptPath: config.assets.pvDriver.path,
    pexScriptPath: config.assets.pexDriver.path, charBridgeScriptPath: config.assets.charBridge.path,
    drcDeckPath: config.assets.pdkDrcDeck.path, feolDeckPath: config.assets.pvFeolDeck.path, lvsDeckPath: config.assets.pdkLvsDeck.path, klayoutPath: '/usr/bin/klayout',
  } as const;
  const layoutBinding = {
    producer: config.layoutGeneration.producer, request: config.layoutGeneration.request,
    cell: { master: config.cell.master, subckt: config.cell.subckt, netlist: config.cell.netlist, gds: config.cell.gds, lef: config.cell.lef, lefEvidence: config.cell.lefEvidence, pv: config.cell.pv, pex: config.cell.pex, extractionEvidence: config.cell.extractionEvidence },
  };
  const native = createAcgGenerationRuntime({ ...common, retainedLayout: layoutBinding }, repos, storage, outcomes, authorize);
  const model = createAcgModelVariantRuntime({ ...common }, repos, storage, outcomes, authorize);
  const lef = createAcgLefRuntime({ ...common }, repos, storage, outcomes, authorize);
  const pv = createAcgPvRuntime({ ...common, schematicSubckt: config.cell.subckt, pdkRoot: config.pdkRoot }, config.pdkInventory, repos, storage, outcomes, authorize);
  const char = createAcgCharRuntime({ ...common, ...config.charRuntime, pexScriptPath: config.charRuntime.pexDriver.path, charBridgeScriptPath: config.charRuntime.charBridge.path, latchProducer: config.charRuntime.latchProducer }, repos, storage, outcomes, authorize);
  const getRefs = (ownerId: string, id: string, kind: string): any[] => {
    const stage = repository.stages(ownerId, id).find((s) => s.kind === kind && s.status === 'succeeded');
    if (!stage) throw new Error('Prior successful stage required: ' + kind);
    return JSON.parse(String(stage.artifacts_json || '[]')) as Array<{ artifactId: string; relativePath: string; sha256: string }>;
  };
  const artifact = (refs: any[], role: string): any => {
    const found = refs.filter((r) => repos.artifacts.get(r.artifactId)?.role === role);
    if (found.length !== 1) throw new Error('Unique prior artifact required: ' + role);
    return found[0];
  };
  const runtime: AcgCoordinatorRuntime = {
    async prepare(ownerId, id, stageId) {
      const current = await load(), workflow = repository.get(ownerId, id), stage = repository.stages(ownerId, id).find((s) => s.id === stageId);
      if (!workflow || !stage || !stage.job_id || !authorize(ownerId, String(stage.job_id))) throw new Error('Diagnostic stage runtime is unavailable');
      const snapshot = JSON.parse(String(workflow.identity_json)) as { identity: AcgCellgenIdentity; configSha256: string };
      if (snapshot.configSha256 !== current.configSha256 || snapshot.identity.imageDigest !== current.imageDigest || snapshot.identity.nativeProfileSha256 !== current.nativeProfile.sha256) throw new Error('Retained-layout workflow snapshot differs from loaded configuration');
      let inputs;
      let layoutTop: string | undefined;
      const stageIdentity = stage.kind === 'lef' || stage.kind === 'pv'
        ? { ...snapshot.identity, cellName: current.cell.subckt } : snapshot.identity;
      if (stage.kind === 'generate') inputs = await buildRetainedLayoutInputs({ ...current.layoutGeneration, cell: layoutBinding.cell });
      else if (stage.kind === 'model-variant') inputs = await buildModelVariantInputs(snapshot.identity, current.assets.modelInventory, current.assets.modelEntry, current.assets.modelVariant);
      else if (stage.kind === 'char-bridge') {
        if (current.cell.charCategory === 'static-tie' || current.cell.charCategory === 'combinational') {
          const generate = getRefs(ownerId, id, 'generate'), lefRefs = getRefs(ownerId, id, 'lef'), pvRefs = getRefs(ownerId, id, 'pv'), modelRefs = getRefs(ownerId, id, 'model-variant');
          const gds = artifact(generate, 'gds'), lefFile = artifact(lefRefs, 'lef'), lefEvidence = artifact(lefRefs, 'lefEvidence'), pvSummary = artifact(pvRefs, 'pv'), modelManifest = artifact(modelRefs, 'modelVariant');
          const read = (r: any) => verifiedPipelineArtifact(repos, storage, ownerId, r);
          const evidence = JSON.parse((await read(lefEvidence)).toString('utf8'));
          const bridge = JSON.parse((await verifiedFile(current.charRuntime.bridgeTemplate)).toString('utf8'));
          const cell = bridge.scanLibcharConfig?.cells?.[0];
          if (!cell || !Array.isArray(cell.inputs)) throw new Error('Missing frozen cell semantics');
          const ports = [...cell.inputs, cell.output, cell.power, cell.ground, ...Object.keys(cell.bodyPins || {})];
          verifyCharPvSummary(await read(pvSummary), gds.sha256, ports);
          const manifest = JSON.parse((await read(modelManifest)).toString('utf8'));
          if (!Array.isArray(manifest.files) || !manifest.files.length || manifest.files.length > 100) throw new Error('Invalid model closure');
          inputs = [
            { relativePath: 'cell.gds', role: 'generation-gds', artifact: gds },
            { relativePath: 'cell.lef', role: 'lef', artifact: lefFile },
            { relativePath: 'lef-evidence.json', role: 'lef-evidence', artifact: lefEvidence },
            { relativePath: 'pv-summary.json', role: 'pv', artifact: pvSummary },
            { relativePath: 'model-manifest.json', role: 'model-manifest', artifact: modelManifest },
            { relativePath: 'pex-template.json', role: 'char-template', content: await verifiedFile(current.charRuntime.pexTemplate), sha256: current.charRuntime.pexTemplate.sha256 },
            { relativePath: 'bridge-template.json', role: 'char-template', content: await verifiedFile(current.charRuntime.bridgeTemplate), sha256: current.charRuntime.bridgeTemplate.sha256 },
          ];
          for (const file of manifest.files) {
            if (typeof file.path !== 'string' || file.path.startsWith('/') || file.path.split('/').some((part: string) => !part || part === '.' || part === '..')) throw new Error('Unsafe model path');
            const found = modelRefs.find((ref: any) => ref.relativePath === `results/acg-model-variant/${ref.resultId}/output/model-variant/${file.path}` && ref.sha256 === file.sha256);
            if (!found) throw new Error('Missing model output');
            await read(found);
            inputs.push({ relativePath: 'model/' + file.path, role: 'model-file', artifact: found });
          }
          if (typeof evidence.topcell !== 'string') throw new Error('LEF evidence lacks topcell');
        } else {
          const scale = snapshot.identity.variables.vth0Scale;
          const selected = declaredCharTemplate(current.charRuntime, scale);
          const template = await verifiedFile(selected);
          const filename = current.cell.charCategory === 'sequential' ? 'dff-request.json' : 'latch-request.json';
          inputs = [{ relativePath: filename, role: 'char-template', content: template, sha256: selected.sha256 }];
          const request = JSON.parse(template.toString('utf8'));
          const extraction = await verifiedFile(current.cell.extractionEvidence);
          const proof = JSON.parse(extraction.toString('utf8'));
          if (proof.extractionScope === 'parasitic-rc' && request.extractedNetlist && request.extractionEvidence) {
            if (request.extractedNetlist.sha256 !== current.cell.pex.sha256 || request.extractionEvidence.sha256 !== current.cell.extractionEvidence.sha256
                || (proof.gdsSha256 !== request.gds?.sha256 && current.cell.gds.sha256 !== request.gds?.sha256)
                || proof.schemaVersion !== 'acg.extracted-spice.v1' || proof.status !== 'PASS' || proof.parasiticsIncluded !== true
                || proof.extractedNetlistSha256 !== current.cell.pex.sha256) throw Error('Sequential characterization extraction differs from the retained layout');
            if (proof.gdsSha256 !== current.cell.gds.sha256) {
              const audit = current.charRuntime.coordinateGeometryAudit;
              if (!audit) throw Error('Missing measured row geometry audit');
              const bytes = await verifiedFile(audit);
              verifyMeasuredRowGeometry(JSON.parse(bytes.toString('utf8')),proof.gdsSha256,current.cell.gds.sha256);
              inputs.push({relativePath:'extraction-geometry.json',role:'extractionGeometry',content:bytes,sha256:audit.sha256});
            }
            inputs.push({ relativePath: 'extracted.rc.spice', role: 'extractedNetlist', content: await verifiedFile(current.cell.pex), sha256: current.cell.pex.sha256 },
              { relativePath: 'extraction-evidence.json', role: 'extractionEvidence', content: extraction, sha256: current.cell.extractionEvidence.sha256 });
          }
          if (scale !== 1) {
            const prior = artifact(getRefs(ownerId, id, 'model-variant'), 'modelVariant');
            const bytes = await verifiedPipelineArtifact(repos, storage, ownerId, prior);
            const variant = JSON.parse(bytes.toString('utf8'));
            const evidence = JSON.parse(template.toString('utf8')).sourceProvenance?.thresholdVariant;
            if (prior.sha256 !== evidence?.platformManifest?.sha256 || Number(variant.scale) !== scale
                || variant.writerSha256 !== snapshot.identity.sourceHashes.modelVariantWriter
                || variant.sourceInventorySha256 !== snapshot.identity.sourceHashes.modelSourceInventory)
              throw new Error('Measured characterization differs from preceding model stage');
          }
        }
      } else {
        const generation = getRefs(ownerId, id, 'generate'), gds = artifact(generation, 'gds'), manifest = artifact(generation, 'generation');
        if (stage.kind === 'lef') inputs = await buildLefInputs(stageIdentity, current.assets, current.cell.netlist, gds, manifest);
        else {
          const lefRefs = getRefs(ownerId, id, 'lef'), evidenceRef = artifact(lefRefs, 'lefEvidence');
          const evidence = JSON.parse((await verifiedFile(current.cell.lefEvidence)).toString('utf8')) as { topcell?: unknown; gdsSha256?: unknown };
          if (typeof evidence.topcell !== 'string' || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(evidence.topcell)) throw new Error('LEF evidence does not bind PV layout top');
          layoutTop = evidence.topcell;
          inputs = await buildPvInputs(stageIdentity, current.assets, current.cell.netlist, current.pdkRoot, current.pdkInventory, gds, layoutTop);
          inputs.push({ relativePath: 'lef-evidence.json', role: 'acg-lef-evidence', artifact: evidenceRef });
        }
      }
      return {
        inputs,
        parameters: { acgCellgenIdentity: JSON.parse(JSON.stringify(snapshot.identity)), acgDiagnostic: true, ...(layoutTop ? { acgLayoutTop: layoutTop } : {}) } as JsonObject,
        configurationHash: moduleConfigurationHash(repos, stage.kind === 'generate' ? 'acg-cellgen' : stage.kind === 'model-variant' ? 'acg-model-variant' : stage.kind === 'lef' ? 'acg-lef-writer' : stage.kind === 'pv' ? 'acg-pv' : 'acg-char-bridge'),
      };
    },
    async artifacts(ownerId, id, stageId) {
      const stage = repository.stages(ownerId, id).find((s) => s.id === stageId), job = stage?.job_id ? repos.jobs.get(String(stage.job_id)) : null;
      if (!job || job.ownerId !== ownerId || !job.resultId) throw new Error('Diagnostic child result is unavailable');
      return repos.artifacts.listJob(job.id).filter((a) => a.resultId === job.resultId).map((a) => ({ sourceJobId: job.id, resultId: job.resultId!, artifactId: a.id, relativePath: a.relativePath, sha256: a.sha256, sizeBytes: a.sizeBytes }));
    },
  };
  return { adapters: createAcgCellgenAdapters(repos, { 'acg-cellgen': native, 'acg-model-variant': model, 'acg-lef-writer': lef, 'acg-pv': pv, 'acg-char-bridge': char }, true, authorize), runtime };
}
