import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';
import { isDeepStrictEqual } from 'node:util';
import { validCellVariables } from './contracts.ts';
import { researchLibraryPreflight } from './researchLibraryPreflight.ts';
import { createHash } from 'node:crypto';
import type { FastifyInstance, FastifyRequest } from 'fastify';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import { ApiError } from '../../app/api/errors.ts';
import { success } from '../../app/api/http.ts';
import { csrfGuard, requireUser } from '../../app/auth/guards.ts';
import { verifiedFile } from './diagnosticConfig.ts';
import { experimentalCatalogRef, experimentalOwnerAllowed } from './experimentalBootstrap.ts';
import { loadAcgExperimentalCatalog, type AcgExperimentalCatalog } from './experimentalCatalog.ts';
import { canPrepareResearchLibrary, LibraryPreparation, parseLibraryManifest, preparationSettled, preparationSummary } from './libraryPreparation.ts';
import { loadResearchLibraryRecipe, researchLibraryRecipeRef, type ResearchLibraryRecipe } from './researchLibraryRecipe.ts';

const COORDINATES = ['h7-v095', 'h7-v105', 'h9-v095', 'h9-v105'] as const;
type Coordinate = typeof COORDINATES[number];
type Ref = { path: string; sha256: string };

const coordinateScale = (coordinate: Coordinate): 0.95 | 1.05 => (coordinate.endsWith('v095') ? 0.95 : 1.05);
const pointVariables = (coordinate: Coordinate) => ({
  cell_height_tracks: Number(coordinate[1]),
  vth0Scale: coordinateScale(coordinate),
  pin_access_count: 1 as const,
  pin_offset_phase: 0 as const,
  tx_arrangement: 'fold' as const,
});
const configurationId = (refs: { recipe: Ref; catalog: Ref }): string =>
  createHash('sha256').update(refs.recipe.sha256 + '/' + refs.catalog.sha256).digest('hex');
const isRef = (value: unknown): value is Ref => !!value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value as Record<string, unknown>).sort().join(',') === 'path,sha256' && typeof (value as Ref).path === 'string' && typeof (value as Ref).sha256 === 'string' && /^[a-f0-9]{64}$/.test((value as Ref).sha256);
const requestKey = (groupId: string, coordinate: string, recipe: Ref, catalog: Ref): string => `acg-lib-${createHash('sha256').update(`${groupId}\0${coordinate}\0${recipe.sha256}\0${catalog.sha256}`).digest('hex').slice(0, 56)}`;

async function checkVariablePoint(group: ResearchLibraryRecipe['groups'][number], catalog: AcgExperimentalCatalog, variables: AcgCellgenIdentity['variables']) {
  const endpoint = COORDINATES.find(key => isDeepStrictEqual(pointVariables(key), variables));
  const coordinate: Coordinate = endpoint ?? (variables.cell_height_tracks === 7 ? 'h7-v095' : 'h9-v095');
  const point = group.points[coordinate];
  if (!endpoint) {
    const upper = group.points[variables.cell_height_tracks === 7 ? 'h7-v105' : 'h9-v105'];
    if (!isDeepStrictEqual(upper.manifest, point.manifest) || !isDeepStrictEqual(upper.settings, point.settings))
      throw new ApiError(400, 'AMBIGUOUS_LIBRARY_RECIPE', 'Threshold endpoints use different library construction settings');
  }
  const readiness = await researchLibraryPreflight(group, catalog, {
    arrangement: variables.tx_arrangement, count: variables.pin_access_count, phase: variables.pin_offset_phase,
  }, {coordinate, scale: variables.vth0Scale});
  return {coordinate: endpoint ?? null, variables, ready: readiness.ready,
    issues: readiness.issues.map(({master, code, message}) => ({master, code, message}))};
}

/**
 * Minimal, real web API for the M02-D "automatic library preparation" demo.
 *
 * It reuses the existing `LibraryPreparation` service, the frozen research-library recipe and the
 * experimental catalog. It only creates and reads real preparation rows; the actual EDA execution
 * remains with the worker coordinator. Nothing here is qualification, Ibex or scientific acceptance.
 */
export function registerResearchLibraryPreparationRoutes(app: FastifyInstance, repositories: Repositories, storage?: StorageService): void {
  const authorize = (request: FastifyRequest): void => {
    const user = request.edaUser!;
    if (user.role !== 'admin' && !experimentalOwnerAllowed(repositories, user.id)) throw new ApiError(403, 'LIBRARY_PREPARATION_FORBIDDEN', 'Administrator or configured experimental owner is required');
  };
  const readGate = [requireUser, async (request: FastifyRequest) => authorize(request)];
  const writeGate = [...readGate, csrfGuard(repositories)];
  const configuration = (): { recipe: Ref; catalog: Ref } => {
    let catalog: Ref | null;
    try {
      catalog = experimentalCatalogRef();
    } catch {
      throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Both experimental catalog path and hash are required');
    }
    const recipe = researchLibraryRecipeRef();
    if (!recipe || !catalog) throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library recipe and experimental catalog are not configured');
    return { recipe, catalog };
  };
  const load = async (refs: { recipe: Ref; catalog: Ref }): Promise<{ recipe: ResearchLibraryRecipe; catalog: AcgExperimentalCatalog }> => {
    try {
      return { recipe: await loadResearchLibraryRecipe(refs.recipe), catalog: await loadAcgExperimentalCatalog(refs.catalog, '/usr/bin/podman') };
    } catch {
      throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Configured research library recipe or experimental catalog is unavailable');
    }
  };
  const prototypeReferenceLiberty = async (recipe: ResearchLibraryRecipe): Promise<Ref> => {
    let prototype: unknown;
    try {
      prototype = JSON.parse((await verifiedFile(recipe.prototype)).toString('utf8'));
    } catch {
      throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library prototype is unavailable');
    }
    const liberty = (prototype as { qualification?: { reference?: { liberty?: unknown } } })?.qualification?.reference?.liberty;
    if (!isRef(liberty)) throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library prototype reference Liberty is not bound');
    try {
      await verifiedFile(liberty);
    } catch {
      throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library prototype reference Liberty is unavailable');
    }
    return liberty;
  };
  const preparationView = (owner: string, id: string) => {
    const library = new LibraryPreparation(repositories, storage as StorageService);
    const current = library.get(owner, id);
    if (!current) return null;
    const view = preparationSummary(id,current);
    let assemblyJson: Record<string, unknown> | null = null;
    if (typeof current.preparation.assembly_json === 'string' && current.preparation.assembly_json) {
      try { assemblyJson = JSON.parse(current.preparation.assembly_json) as Record<string, unknown>; } catch { assemblyJson = null; }
    }
    const settled = preparationSettled(current);
    const stopped = settled && ['blocked','failed','cancelled'].includes(String(current.preparation.status));
    const publicAssemblyFailure = 'Library assembly failed; check the configured inputs and generated artifacts.';
    const issue = view.issue && assemblyJson?.issue === publicAssemblyFailure ? publicAssemblyFailure : view.issue;
    const source = assemblyJson?.outputs && typeof assemblyJson.outputs === 'object'
      ? assemblyJson.outputs as Record<string, unknown> : assemblyJson;
    const roles = ['liberty', 'lef', 'masterList', 'commonGds'] as const;
    const outputs = source && roles.some(role => isRef(source[role]))
      ? Object.fromEntries(roles.map(role => [role, isRef(source[role]) ? source[role] : null])) : null;
    const assemblyManifest = assemblyJson && typeof assemblyJson.manifest === 'object' && assemblyJson.manifest ? assemblyJson.manifest : null;
    const settings = JSON.parse(String(current.preparation.settings_json));
    const manifest = JSON.parse(String(current.preparation.manifest_json));
    const variables = { cell_height_tracks: manifest.height, vth0Scale: settings.scale,
      pin_access_count: settings.pinAccessCount, pin_offset_phase: settings.pinOffsetPhase,
      tx_arrangement: settings.arrangement };
    const stageProgress = (workflowId: unknown) => {
      if (typeof workflowId !== 'string') return null;
      const stages = library.workflows.stages(owner, workflowId);
      const stage = stages.find(row => row.status !== 'succeeded') ?? stages.at(-1);
      if (!stage) return null;
      const child = typeof stage.job_id === 'string' ? repositories.jobs.get(stage.job_id) : null;
      const job = child?.ownerId === owner && child.moduleId === stage.module_id ? child : null;
      const error = stage.error_json ? JSON.parse(String(stage.error_json)) : job?.error;
      const status = stage.status === 'preparing' && job && ['queued','running','failed','cancelled','interrupted'].includes(job.status)
        ? job.status : String(stage.status);
      return { completed: stages.filter(row => row.status === 'succeeded').length, total: stages.length,
        kind: String(stage.kind), status, jobId: job?.id ?? null,
        message: typeof error?.message === 'string' ? error.message : null };
    };
    return {
      id,
      ...(/^acg-lib-[0-9a-f]{56}$/.test(String(current.preparation.request_key)) ? {
        submissionKey: String(current.preparation.request_key),
        manifestSha256: String(current.preparation.manifest_sha256),
      } : {}),
      ...(validCellVariables(variables) ? { variables } : {}),
      status: String(current.preparation.status),
      settled,
      issue,
      schemaVersion: 'acg.research-library-preparation-view.v1' as const,
      items: current.items.map((item, index) => ({
        master: String(item.master),
        function: String(item.function_name),
        progress: stageProgress(item.workflow_id),
        actualMaster: typeof item.actual_master === 'string' ? item.actual_master : null,
        status: view.items[index]!.status,
        workflowId: typeof item.workflow_id === 'string' ? item.workflow_id : null,
        issue: view.items[index]!.issue,
      })),
      assembly: {
        status: stopped ? String(current.preparation.status) : view.assembly,
        eligible: assemblyJson?.eligible === true,
        outputs,
        dffTimingIssues: Array.isArray(assemblyJson?.dffTimingIssues) ? assemblyJson.dffTimingIssues : null,
        manifest: assemblyManifest,
        limitations: Array.isArray(assemblyJson?.limitations) ? assemblyJson.limitations : [],
      },
      issues: current.items
        .filter((item) => typeof item.issue === 'string' && item.issue)
        .map((item) => ({ master: String(item.master), issue: String(item.issue) })),
    };
  };

  app.get('/api/acg-cellgen/research-library-options', { preHandler: readGate }, async (request) => {
    authorize(request);
    let refs: { recipe: Ref; catalog: Ref };
    try {
      refs = configuration();
    } catch (error) {
      return success({ available: false, reason: error instanceof ApiError ? error.message : 'Research library configuration is unavailable', groups: [], recipe: null, catalog: null });
    }
    try {
      const { recipe } = await load(refs);
      return success({
        available: true,
        canSubmit: canPrepareResearchLibrary(repositories, request.edaUser!.id),
        configurationId: configurationId(refs),
        supportsVariableRequests: true,
        supportsVariablePreflight: true,
        reason: null,
        recipe: { path: refs.recipe.path, sha256: refs.recipe.sha256 },
        catalog: { path: refs.catalog.path, sha256: refs.catalog.sha256 },
        groups: recipe.groups.map((group) => ({ id: group.id, label: group.label, coordinates: [...COORDINATES], points: COORDINATES.map(coordinate => ({ coordinate, variables: pointVariables(coordinate) })) })),
        researchNotice: 'Research library preparation is dispatched through the platform worker; preparation alone is not qualification, Ibex PPA, or scientific acceptance.',
      });
    } catch (error) {
      return success({ available: false, reason: error instanceof ApiError ? error.message : 'Configured research library recipe or catalog is unavailable', groups: [], recipe: null, catalog: null });
    }
  });

  app.post('/api/acg-cellgen/research-library-preflight', { preHandler: readGate }, async (request) => {
    const body = request.body as {groupId?: unknown; points?: unknown} | null;
    if (!body || typeof body.groupId !== 'string' || !Array.isArray(body.points) || !body.points.length ||
        body.points.length > 48 || !body.points.every(validCellVariables)) {
      throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'Supply a group and one to 48 valid parameter vectors');
    }
    const refs = configuration();
    const id = configurationId(refs);
    if (request.headers['if-match'] !== JSON.stringify(id))
      throw new ApiError(412, 'LIBRARY_CONFIGURATION_CHANGED', 'Refresh the configuration before checking the design');
    const {recipe, catalog} = await load(refs);
    const group = recipe.groups.find(entry => entry.id === body.groupId);
    if (!group) throw new ApiError(404, 'LIBRARY_GROUP_NOT_FOUND', 'Research library group not found');
    const points = [];
    for (const variables of body.points) points.push(await checkVariablePoint(group, catalog, variables));
    return success({configurationId: id, groupId: group.id, points});
  });

  app.post('/api/acg-cellgen/research-library-preparations', { preHandler: writeGate }, async (request) => {
    authorize(request);
    if (!storage) throw new ApiError(503, 'LIBRARY_PREPARATION_UNAVAILABLE', 'Library preparation storage is not configured');
    const body = request.body as Record<string, unknown> | null;
    if (!body || typeof body !== 'object' || Array.isArray(body) || !['coordinate,groupId','groupId,variables'].includes(Object.keys(body).sort().join(','))) throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'Supply groupId and either coordinate or variables');
    const groupId = body.groupId;
    const sample = body.variables;
    const variablesRequested = validCellVariables(sample) ? sample : null;
    if ('variables' in body && !variablesRequested) throw new ApiError(400,'INVALID_LIBRARY_REQUEST','Invalid cell variable vector');
    const endpoint = variablesRequested && COORDINATES.find(key => isDeepStrictEqual(pointVariables(key),variablesRequested));
    const coordinate = variablesRequested ? endpoint ?? `h${variablesRequested.cell_height_tracks}-v095` : body.coordinate;
    if (typeof groupId !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(groupId)) throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'Invalid groupId');
    if (typeof coordinate !== 'string' || !(COORDINATES as readonly string[]).includes(coordinate)) throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'coordinate must be one of h7-v095, h7-v105, h9-v095, h9-v105');
    const refs = configuration();
    if (request.headers['if-match'] !== undefined && request.headers['if-match'] !== JSON.stringify(configurationId(refs))) {
      throw new ApiError(412, 'LIBRARY_CONFIGURATION_CHANGED', 'Research library recipe or catalog changed. Refresh available configurations before submitting.');
    }
    const { recipe, catalog } = await load(refs);
    const group = recipe.groups.find((entry) => entry.id === groupId);
    if (!group) throw new ApiError(404, 'LIBRARY_GROUP_NOT_FOUND', 'Research library group not found');
    const point = group.points[coordinate as Coordinate];
    if (!point) throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'Research library point not found for coordinate');
    let manifest: ReturnType<typeof parseLibraryManifest>;
    try {
      manifest = parseLibraryManifest(await verifiedFile(point.manifest));
    } catch {
      throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library manifest is unavailable or invalid');
    }
    const variables = variablesRequested ?? pointVariables(coordinate as Coordinate);
    let identity = coordinate;
    let namedCoordinate: string | null = coordinate;
    if (variablesRequested) {
      namedCoordinate = endpoint ?? null;
      identity = endpoint ?? JSON.stringify([variables.cell_height_tracks,variables.vth0Scale,variables.pin_access_count,variables.pin_offset_phase,variables.tx_arrangement]);
      const readiness = await checkVariablePoint(group, catalog, variablesRequested);
      if (!readiness.ready) throw new ApiError(422,'UNSUPPORTED_LIBRARY_POINT','One or more required cells cannot implement the requested parameters',{variables,issues:readiness.issues});
    }
    if (manifest.height !== variables.cell_height_tracks) throw new ApiError(503, 'LIBRARY_CONFIG_UNAVAILABLE', 'Research library manifest height differs from the selected coordinate');
    const referenceLiberty = manifest.requirements ? await prototypeReferenceLiberty(recipe) : undefined;
    const settings = {
      ...point.settings,
      scale: variables.vth0Scale,
      pinAccessCount: variables.pin_access_count,
      pinOffsetPhase: variables.pin_offset_phase,
      arrangement: variables.tx_arrangement,
      ...(referenceLiberty ? { referenceLiberty } : {}),
    };
    const library = new LibraryPreparation(repositories, storage);
    let id: string;
    try {
      id = await library.create(request.edaUser!.id, requestKey(groupId, identity, refs.recipe, refs.catalog), point.manifest, catalog, settings);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (/idempotency conflict/i.test(message)) throw new ApiError(409, 'LIBRARY_IDEMPOTENCY_CONFLICT', 'The same request key was already used with different settings');
      if (/authorization required/i.test(message)) throw new ApiError(403, 'LIBRARY_PREPARATION_FORBIDDEN', 'ACG and DTCO experimental-owner authorization is required');
      throw new ApiError(400, 'LIBRARY_PREPARATION_REJECTED', message);
    }
    return success({ ...preparationView(request.edaUser!.id, id), groupId, coordinate: namedCoordinate, ...(variablesRequested ? {variables} : {}), manifest: point.manifest });
  });

  app.get('/api/acg-cellgen/research-library-preparations/:id', { preHandler: readGate }, async (request) => {
    authorize(request);
    const id = String((request.params as { id: string }).id);
    if (!id) throw new ApiError(400, 'INVALID_LIBRARY_REQUEST', 'Preparation id is required');
    const view = preparationView(request.edaUser!.id, id);
    if (!view) throw new ApiError(404, 'NOT_FOUND', 'Research library preparation not found');
    return success(view);
  });
}
