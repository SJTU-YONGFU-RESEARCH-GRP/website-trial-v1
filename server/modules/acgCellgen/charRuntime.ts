import { declaredCharTemplate, type DeclaredCharTemplates } from './coordinateCharTemplate.ts';
import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import type { ModuleAdapterV1 } from '../../../shared/contracts/v1.ts';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import type { CoreStepExecutionContextV1 } from '../../app/process/coreContext.ts';
import { AcgBridgeOutcomeService } from './bridgeOutcome.ts';
import { buildAcgNativePlan, type AcgNativeBindings } from './nativePlan.ts';
import { executeAcgNativeStep } from './nativeExecution.ts';
import { validateBridge, validateIdentity } from './contracts.ts';
import { buildBridgeRequest, buildPexRequest, verifyCharPvSummary } from './charInputs.ts';
import { verifyObservedRuntime } from './charRuntimeInventory.ts';
import { parseLatchCharOutput, latchPairedFiles } from './latchChar.ts';
import { parseSequentialCharOutput } from './sequentialChar.ts';
import { verifiedFile, verifyPexFence } from './diagnosticConfig.ts';
import type { GenerationSource } from './generationInputs.ts';
const sha = (x: Buffer) => createHash('sha256').update(x).digest('hex');
export interface AcgCharBindings extends AcgNativeBindings, DeclaredCharTemplates {
    pexInventory: GenerationSource;
    charInventory: GenerationSource;
    runtimeVerifier: GenerationSource;
    pexInterpreter: string;
    charInterpreter: string;
    pexTemplate: GenerationSource;
    bridgeTemplate: GenerationSource;
    pexDriver: GenerationSource;
    charBridge: GenerationSource;
    scanLibchar: GenerationSource;
    ppaCharacterize: GenerationSource;
    processFenceEvidence: GenerationSource;
    staticChar?: GenerationSource;
    /** Declared transparent-latch producer (retained-layout latch cells only). */
    latchProducer?: GenerationSource;
    /** Declared sequential (DFF_RESET/DFF_SET) producer (declared sequential cells only). */
    sequentialProducer?: GenerationSource;
    coordinateSequentialProducers?: Partial<Record<string, GenerationSource>>;
}
/** Restricted diagnostic runtime. Caller must stage only authenticated artifacts from successful earlier workflow children. */
export function createAcgCharRuntime(b: AcgCharBindings, repos: Repositories, storage: StorageService, outcomes: AcgBridgeOutcomeService, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repos.users.get(ownerId)?.role==='admin'): ModuleAdapterV1 {
    const templateFor = (parameters: Record<string, unknown>) =>
        b.sequentialProducer || b.latchProducer
            ? declaredCharTemplate(b, (parameters.acgCellgenIdentity as AcgCellgenIdentity).variables.vth0Scale)
            : b.bridgeTemplate;
    const producerFor = (parameters: Record<string, unknown>) =>
        b.coordinateSequentialProducers?.[String((parameters.acgCellgenIdentity as AcgCellgenIdentity).variables.vth0Scale)] ?? b.sequentialProducer;
    const verify = async (parameters: Record<string, unknown>) => {
        const producer = b.sequentialProducer && producerFor(parameters);
        if (
            b.pexScriptPath !== b.pexDriver.path ||
            b.charBridgeScriptPath !== b.charBridge.path ||
            b.scanLibchar.path !== path.resolve(path.dirname(b.charBridge.path), '../dtco/scan_libchar.py') ||
            b.ppaCharacterize.path !== path.resolve(path.dirname(b.charBridge.path), '../ppa/characterize.py')
        ) throw new Error('Characterization source paths differ');
        await Promise.all([
            verifiedFile(b.pexDriver), verifiedFile(b.charBridge),
            verifiedFile(b.scanLibchar), verifiedFile(b.ppaCharacterize),
            ...(b.staticChar ? [verifiedFile(b.staticChar)] : []),
            ...(b.latchProducer ? [verifiedFile(b.latchProducer)] : []),
            ...(producer ? [verifiedFile(producer)] : []),
            verifyPexFence(b.processFenceEvidence, b.pexDriver),
            verifyObservedRuntime(b.pexInventory, b.runtimeVerifier, b.pexInterpreter),
            verifyObservedRuntime(b.charInventory, b.runtimeVerifier, b.charInterpreter),
        ]);
    };
    const validate: ModuleAdapterV1['validateDraft'] = async (c) => { try {
        validateIdentity(c.job.parameters.acgCellgenIdentity);
        if (c.job.parameters.acgDiagnostic !== true || !authorize(c.job.ownerId,c.job.id))
            throw new Error('Authorized research diagnostic required');
        if (b.sequentialProducer) {
            if (c.files.find(f => f.relativePath === 'dff-request.json')?.sha256 !== templateFor(c.job.parameters).sha256)
                throw new Error('Frozen DFF characterization request differs');
            return { valid: true, errors: [], warnings: ['Declared sequential characterization assembled from real prior measurements and measured new-source leakage; no new timing measurement and not qualification.'] };
        }
        if (b.latchProducer) {
            if (c.files.find(f => f.relativePath === 'latch-request.json')?.sha256 !== templateFor(c.job.parameters).sha256)
                throw new Error('Frozen latch characterization request differs');
            return { valid: true, errors: [], warnings: ['Declared latch characterization assembled from real prior measurements; no new measurement and not qualification.'] };
        }
        for (const [name, digest] of [['pex-template.json', b.pexTemplate.sha256], ['bridge-template.json', b.bridgeTemplate.sha256]] as const)
            if (c.files.find(f => f.relativePath === name)?.sha256 !== digest)
                throw new Error('Frozen characterization template differs');
        for (const name of ['cell.gds', 'cell.lef', 'lef-evidence.json', 'pv-summary.json', 'model-manifest.json'])
            if (!c.files.some(f => f.relativePath === name))
                throw new Error('Missing prior-stage characterization input: ' + name);
        return { valid: true, errors: [], warnings: ['Observed host runtime is research-only and is not hermetic.'] };
    }
    catch (e) {
        return { valid: false, warnings: [], errors: [{ type: 'validation', code: 'ACG_CHAR_INVALID', message: e instanceof Error ? e.message : 'Invalid characterization inputs', stepId: null, retryable: false, details: null }] };
    } };
    return { moduleId: 'acg-char-bridge', async capabilities() { return []; }, validate, validateDraft: validate,
        async buildPlan(c) { const check = await validate(c); if (!check.valid)
            throw new Error(check.errors[0].message); await verify(c.job.parameters); for (const [id, exe] of [['acg-pex-python', b.pexInterpreter], ['acg-char-python', b.charInterpreter]] as const) {
            const snapshot = c.job.toolConfigurations.find(t => t.toolId === id);
            const live = snapshot && repos.tools.get(snapshot.id);
            if (!live || live.executablePath !== exe || live.environmentNames.length || Object.keys(live.environment).length)
                throw new Error('Characterization interpreter configuration differs');
        } const template = JSON.parse((await verifiedFile(templateFor(c.job.parameters))).toString('utf8'));
        let charCategory: 'static-tie' | 'combinational' | 'transparent-latch' | 'sequential';
        if (b.sequentialProducer) {
            if (template?.schemaVersion !== 'acg.dff-producer-request.v1')
                throw new Error('Invalid frozen DFF request template');
            charCategory = 'sequential';
        } else if (b.latchProducer) {
            if (template?.schemaVersion !== 'acg.latch-producer-request.v1')
                throw new Error('Invalid frozen latch request template');
            charCategory = 'transparent-latch';
        } else {
            const templateCell = template?.scanLibcharConfig?.cells?.[0];
            if (!templateCell || !Array.isArray(templateCell.inputs))
                throw new Error('Missing frozen cell semantics');
            charCategory = templateCell.inputs.length === 0 ? 'static-tie' as const : 'combinational' as const;
        }
        return buildAcgNativePlan('char-bridge', c.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity, path.join(c.storageRoot, c.job.workspaceRelativePath), c.job.toolConfigurations, b.sequentialProducer ? {...b, sequentialProducer:producerFor(c.job.parameters)} : b, undefined, charCategory); },
        async executeStep(c) {
            await verify(c.job.parameters);
            try {
                const input = path.join(c.workspacePath, 'input'), work = path.join(c.workspacePath, 'work');
                await fs.mkdir(work, { recursive: true });
                if (b.sequentialProducer) {
                    const f = c.job.inputManifest.files.find(x => x.relativePath === 'dff-request.json'), p = path.join(input, 'dff-request.json');
                    if (!f || f.sha256 !== templateFor(c.job.parameters).sha256 || await fs.realpath(p) !== p || sha(await fs.readFile(p)) !== f.sha256)
                        throw new Error('Frozen DFF characterization request changed');
                    await fs.copyFile(p, path.join(work, 'char-request.json'));
                    return await executeAcgNativeStep(c as CoreStepExecutionContextV1, repos, storage, outcomes);
                }
                if (b.latchProducer) {
                    const f = c.job.inputManifest.files.find(x => x.relativePath === 'latch-request.json'), p = path.join(input, 'latch-request.json');
                    if (!f || f.sha256 !== templateFor(c.job.parameters).sha256 || await fs.realpath(p) !== p || sha(await fs.readFile(p)) !== f.sha256)
                        throw new Error('Frozen latch characterization request changed');
                    await fs.copyFile(p, path.join(work, 'char-request.json'));
                    return await executeAcgNativeStep(c as CoreStepExecutionContextV1, repos, storage, outcomes);
                }
                const ref = async (name: string): Promise<GenerationSource> => { const p = path.join(input, name), f = c.job.inputManifest.files.find(x => x.relativePath === name); if (!f || await fs.realpath(p) !== p || sha(await fs.readFile(p)) !== f.sha256)
                    throw new Error('Frozen characterization input changed: ' + name); return { path: p, sha256: f.sha256 }; };
                const gds = await ref('cell.gds'), lef = await ref('cell.lef'), ev = JSON.parse((await fs.readFile((await ref('lef-evidence.json')).path)).toString('utf8')), pv = await fs.readFile((await ref('pv-summary.json')).path), template = await ref(c.step.stepKey === 'pex' ? 'pex-template.json' : 'bridge-template.json');
                if (ev.gdsSha256 !== gds.sha256 || ev.lefSha256 !== lef.sha256 || typeof ev.topcell !== 'string')
                    throw new Error('LEF evidence differs from candidate');
                const bridge = JSON.parse(await fs.readFile((await ref('bridge-template.json')).path, 'utf8')), cell = bridge.scanLibcharConfig?.cells?.[0];
                if (!cell || !Array.isArray(cell.inputs))
                    throw new Error('Missing cell semantics');
                const ports = [...cell.inputs, cell.output, cell.power, cell.ground, ...Object.keys(cell.bodyPins || {})];
                verifyCharPvSummary(pv, gds.sha256, ports);
                let request: Record<string, unknown>;
                if (c.step.stepKey === 'pex')
                    request = await buildPexRequest(template, gds, ev.topcell, ports, b.substrate);
                else if (c.step.stepKey === 'char-bridge') {
                    if (cell.inputs.length === 0 && b.staticChar && path.dirname(b.staticChar.path) !== path.dirname(b.charBridge.path)) {
                        // The static producer imports these three modules relative to its own file.
                        for (const [source, relative] of [
                            [b.staticChar, 'acg_cellgen/static_char.py'], [b.charBridge, 'acg_cellgen/char_bridge.py'],
                            [b.scanLibchar, 'dtco/scan_libchar.py'], [b.ppaCharacterize, 'ppa/characterize.py'],
                        ] as const) {
                            const target = path.join(work, 'static-runtime', relative);
                            await fs.mkdir(path.dirname(target), { recursive: true });
                            await fs.writeFile(target, await verifiedFile(source), { flag: 'wx', mode: 0o400 });
                        }
                    }
                    const manifest = JSON.parse(await fs.readFile((await ref('model-manifest.json')).path, 'utf8'));
                    if (!Array.isArray(manifest.files) || !manifest.files.length || manifest.files.length > 100)
                        throw new Error('Invalid model closure');
                    const models: GenerationSource[] = [];
                    for (const f of manifest.files) {
                        if (typeof f.path !== 'string' || f.path.startsWith('/') || f.path.split('/').some((x: string) => !x || x === '.' || x === '..'))
                            throw new Error('Unsafe model path');
                        const x = await ref('model/' + f.path);
                        if (x.sha256 !== f.sha256)
                            throw new Error('Model variant differs');
                        models.push(x);
                    }
                    const entry = models.find(x => path.basename(x.path) === 'sky130-tt-teaching-cells.spice');
                    if (!entry)
                        throw new Error('Missing model entry');
                    request = await buildBridgeRequest(template, gds, lef, path.join(c.workspacePath, 'output/pex/extracted.rc.spice'), path.join(c.workspacePath, 'output/pex/extraction-evidence.json'), ev.topcell, b.substrate, models, entry);
                }
                else
                    throw new Error('Invalid characterization step');
                await fs.writeFile(path.join(work, c.step.stepKey === 'pex' ? 'pex-request.json' : 'char-request.json'), JSON.stringify(request), { flag: 'wx', mode: 0o600 });
                return await executeAcgNativeStep(c as CoreStepExecutionContextV1, repos, storage, outcomes);
            }
            finally {
                await verify(c.job.parameters);
            }
        },
        async parseResult(c) {
            await verify(c.job.parameters);
            const declaredRoles = () => ['characterization','liberty',...(c.job.inputManifest.files.some(f => f.relativePath === 'extraction-evidence.json') ? ['charManifest'] : []), ...c.job.inputManifest.files
                .filter(f => ['extracted.rc.spice','extraction-evidence.json','extraction-geometry.json'].includes(f.relativePath))
                .map(f => f.role)];
            if (b.sequentialProducer) {
                const identity = c.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity;
                const requestTemplate = JSON.parse(await fs.readFile(path.join(c.workspacePath, 'input/dff-request.json'), 'utf8'));
                const producer = producerFor(c.job.parameters)!;
                const declared = await parseSequentialCharOutput(c.workspacePath, {
                    producerSha256: producer.sha256,
                    producerPath: producer.path,
                    fullEventLoadEvidence: requestTemplate?.fullEventLoadEvidence,
                    clockStateEvidence: requestTemplate?.clockStateEvidence,
                    releaseStateEvidence: requestTemplate?.releaseStateEvidence,
                    stateDataEvidence: requestTemplate?.stateDataEvidence,
                    asyncStateEvidence: requestTemplate?.asyncStateEvidence,
                    selectedQuietEvidence: requestTemplate?.selectedQuietEvidence,
                    releaseEvidence: requestTemplate?.releaseEvidence,
                    extractedPulseEvidence: requestTemplate?.extractedPulseEvidence,
                    requestSha256: templateFor(c.job.parameters).sha256,
                    master: identity.cellName,
                    function: requestTemplate?.function === 'DFF_SET' ? 'DFF_SET' : 'DFF_RESET',
                });
                return {
                    title: 'Declared sequential characterization diagnostic', summary: { diagnostic: true, declared: true },
                    data: { diagnostic: true, eligible: false, declared: true, records: declared.records, function: declared.function },
                    artifactRoles: [...declaredRoles(), ...(declared.pairedViews ? latchPairedFiles.map(([role])=>role) : [])],
                    parserId: 'acg-char-bridge', parserVersion: '1',
                } as unknown as Awaited<ReturnType<NonNullable<ModuleAdapterV1['parseResult']>>>;
            }
            if (b.latchProducer) {
                const declared = await parseLatchCharOutput(c.workspacePath, { producerPath: b.latchProducer.path, producerSha256: b.latchProducer.sha256, requestSha256: templateFor(c.job.parameters).sha256 });
                return {
                    title: 'Declared latch characterization diagnostic', summary: { diagnostic: true, declared: true },
                    data: { diagnostic: true, eligible: false, declared: true, records: declared.records },
                    artifactRoles: [...declaredRoles(), ...(declared.pairedViews ? latchPairedFiles.map(([role])=>role) : [])],
                    parserId: 'acg-char-bridge', parserVersion: '1',
                } as unknown as Awaited<ReturnType<NonNullable<ModuleAdapterV1['parseResult']>>>;
            }
            const root = path.join(c.workspacePath, 'output/acg-char-bridge');
            const report = JSON.parse(await fs.readFile(path.join(root, 'result.json'), 'utf8'));
            validateBridge(report);
            const template = JSON.parse(await fs.readFile(path.join(c.workspacePath, 'input/bridge-template.json'), 'utf8')), templateCell = template?.scanLibcharConfig?.cells?.[0];
            if (!templateCell || !Array.isArray(templateCell.inputs))
                throw new Error('Missing frozen cell semantics');
            const staticTie = templateCell.inputs.length === 0;
            const expectedBridgeSha = staticTie ? b.staticChar?.sha256 : b.charBridge.sha256;
            if (!expectedBridgeSha)
                throw new Error('Static characterization binding is not configured');
            if (!report.accepted || report.artifacts.extractionScope !== 'parasitic-rc' || report.artifacts.parasiticsIncluded !== true)
                throw new Error('Characterization did not pass RC comparison');
            const obj = report.artifacts as Record<string, any>;
            for (const [key, file] of [
                ['gds', 'input/cell.gds'],
                ['extractedNetlist', 'output/pex/extracted.rc.spice'],
                ['extractionEvidence', 'output/pex/extraction-evidence.json'],
            ] as const) {
                if (obj[key]?.sha256 !== sha(await fs.readFile(path.join(c.workspacePath, file))))
                    throw new Error('Characterization source differs: ' + key);
            }
            if (obj.bridgeScriptSha256 !== expectedBridgeSha || obj.scanLibcharScriptSha256 !== b.scanLibchar.sha256 ||
                (staticTie && obj.charBridgeKernelSha256 !== b.charBridge.sha256) ||
                typeof obj.characterizationConditionsCanonicalJson !== 'string' ||
                sha(Buffer.from(obj.characterizationConditionsCanonicalJson)) !== obj.conditionsSha256)
                throw new Error('Characterization conditions or source differ');
            for (const [key, name] of [
                ['scanLibcharLiberty', 'libcharx/characterized.lib'],
                ['directPathLiberty', 'direct-characterized.lib'],
                ['scanLibcharManifest', 'libcharx/manifest.json'],
            ] as const) {
                const bytes = await fs.readFile(path.join(root, name));
                if ((report.artifacts[key] as { sha256?: string } | undefined)?.sha256 !== sha(bytes))
                    throw new Error('Characterization output differs: ' + key);
            }
            return {
                title: 'Research characterization diagnostic', summary: { diagnostic: true },
                data: { diagnostic: true, eligible: false },
                artifactRoles: ['characterization', 'liberty', 'directLiberty', 'charManifest', 'extractedNetlist', 'extractionEvidence'],
                parserId: 'acg-char-bridge', parserVersion: '1',
            };
        },
        async publishResult() {},
        async collectArtifacts(c) {
            if (b.sequentialProducer || b.latchProducer) {
                const artifacts = [
                    { role: 'characterization', relativePath: 'output/acg-char-bridge/declared-result.json', mediaType: 'application/json', required: true, publish: false },
                    { role: 'liberty', relativePath: 'output/acg-char-bridge/candidate.lib', mediaType: 'text/plain', required: true, publish: false },
                ];
                {
                    const manifest = JSON.parse(await fs.readFile(path.join(c.workspacePath,'output/acg-char-bridge/manifest.json'),'utf8'));
                    if (manifest.pathComparison) for (const [role,,file,mediaType] of latchPairedFiles)
                        artifacts.push({role,relativePath:'output/acg-char-bridge/paired/'+file,mediaType,required:true,publish:false});
                }
                const files = c.job.inputManifest.files;
                if (files.some(f => f.relativePath === 'extracted.rc.spice' || f.relativePath === 'extraction-evidence.json')) {
                    artifacts.push({role:'charManifest',relativePath:'output/acg-char-bridge/manifest.json',mediaType:'application/json',required:true,publish:false});
                    const identity = c.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity;
                    for (const [role, name, key, mediaType] of [
                        ['extractedNetlist','extracted.rc.spice','pex','text/plain'],
                        ['extractionEvidence','extraction-evidence.json','extractionEvidence','application/json'],
                    ] as const) {
                        const staged = files.find(f => f.relativePath === name);
                        if (!staged || staged.sha256 !== identity.sourceHashes[key]) throw Error('Sequential extraction input binding differs');
                        const relativePath = 'input/' + name;
                        await verifiedFile({path:path.join(c.workspacePath,relativePath),sha256:staged.sha256});
                        artifacts.push({role,relativePath,mediaType,required:true,publish:false});
                    }
                }
                const geometry = files.find(f => f.relativePath === 'extraction-geometry.json');
                if (geometry) {
                    const relativePath = 'input/extraction-geometry.json';
                    await verifiedFile({path:path.join(c.workspacePath,relativePath),sha256:geometry.sha256});
                    artifacts.push({role:'extractionGeometry',relativePath,mediaType:'application/json',required:true,publish:false});
                }
                return artifacts;
            }
            return [
                { role: 'characterization', relativePath: 'output/acg-char-bridge/result.json', mediaType: 'application/json', required: true, publish: false },
                { role: 'liberty', relativePath: 'output/acg-char-bridge/libcharx/characterized.lib', mediaType: 'text/plain', required: true, publish: false },
                { role: 'directLiberty', relativePath: 'output/acg-char-bridge/direct-characterized.lib', mediaType: 'text/plain', required: true, publish: false },
                { role: 'charManifest', relativePath: 'output/acg-char-bridge/libcharx/manifest.json', mediaType: 'application/json', required: true, publish: false },
                { role: 'extractedNetlist', relativePath: 'output/pex/extracted.rc.spice', mediaType: 'text/plain', required: true, publish: false },
                { role: 'extractionEvidence', relativePath: 'output/pex/extraction-evidence.json', mediaType: 'application/json', required: true, publish: false },
            ];
        },
    };
}
