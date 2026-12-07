import { createHash } from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import { verifiedFile } from './diagnosticConfig.ts';
import type { GenerationSource } from './generationInputs.ts';
const hash = (bytes: Buffer) => createHash('sha256').update(bytes).digest('hex');
const absolute = (p: string) => { if (!path.isAbsolute(p) || path.normalize(p) !== p)
    throw new Error('Characterization path must be absolute'); return p; };
/** Construct a PEX input from a frozen template and independently verified PV-approved GDS. */
export async function buildPexRequest(template: GenerationSource, gds: GenerationSource, top: string, ports: string[], substrate: string): Promise<Record<string, unknown>> {
    const request = JSON.parse((await verifiedFile(template)).toString('utf8'));
    await verifiedFile(gds);
    if (!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(top) || !Array.isArray(ports) || !ports.length || new Set(ports).size !== ports.length || ports.some(p => !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(p)))
        throw new Error('Invalid frozen PEX cell ports');
    if (!ports.includes(substrate)) throw new Error('PEX substrate must be an explicit declared port');
    if (!request.runtimeArchive || !request.installationReport || !request.expectedRuntimeInventory || !request.expectedKpexInventory || !request.expectedPythonKLayoutInventory)
        throw new Error('Incomplete PEX runtime closure');
    for (const key of ['runtimeArchive', 'installationReport', 'expectedRuntimeInventory', 'expectedKpexInventory', 'expectedPythonKLayoutInventory'])
        await verifiedFile(request[key], key === 'runtimeArchive' ? 64 * 1024 * 1024 : undefined);
    if (typeof request.runtimeRoot !== 'string' || !path.isAbsolute(request.runtimeRoot) || await fs.realpath(request.runtimeRoot) !== request.runtimeRoot)
        throw new Error('Invalid frozen PEX runtime root');
    return { ...request, gds, cell: top, ports, substrateNet: substrate };
}
/** Build the bridge request only after real PEX output is present and cryptographically bound to the candidate. */
export async function buildBridgeRequest(template: GenerationSource, gds: GenerationSource, lef: GenerationSource, extractedPath: string, evidencePath: string, top: string, substrate: string, models: GenerationSource[], modelEntry: GenerationSource): Promise<Record<string, unknown>> {
    const request = JSON.parse((await verifiedFile(template)).toString('utf8'));
    await Promise.all([verifiedFile(gds), verifiedFile(lef), ...models.map(model => verifiedFile(model)), verifiedFile(modelEntry)]);
    if (!models.some(m => m.path === modelEntry.path && m.sha256 === modelEntry.sha256) || new Set(models.map(m => m.path)).size !== models.length)
        throw new Error('Invalid model variant closure');
    const readOutput = async (p: string) => { absolute(p); if (await fs.realpath(p) !== p)
        throw new Error('Unsafe PEX output path'); const stat = await fs.lstat(p); if (!stat.isFile() || stat.size <= 0 || stat.size > 160 * 1024 * 1024)
        throw new Error('Invalid PEX output size'); return fs.readFile(p); };
    const extracted = await readOutput(extractedPath), evidenceBytes = await readOutput(evidencePath);
    const evidence = JSON.parse(evidenceBytes.toString('utf8'));
    if (!extracted.length || evidence.schemaVersion !== 'acg.extracted-spice.v1' || evidence.status !== 'PASS' || evidence.extractionScope !== 'parasitic-rc' || evidence.parasiticsIncluded !== true || evidence.gdsSha256 !== gds.sha256 || evidence.extractedNetlistSha256 !== hash(extracted) || evidence.substrateParameter?.lvs_sub !== substrate)
        throw new Error('PEX evidence does not bind RC extraction to candidate GDS');
    if (Object.hasOwn(request, 'expectedMeasuredExtraction')) {
        const source = request.expectedMeasuredExtraction as GenerationSource;
        const measured = JSON.parse((await verifiedFile(source)).toString('utf8'));
        if (measured.status !== 'PASS' || measured.gdsSha256 !== gds.sha256 ||
            evidence.measuredExtraction?.path !== source.path || evidence.measuredExtraction?.sha256 !== source.sha256)
            throw new Error('PEX did not replay the selected measured extraction');
        for (const key of ['devices', 'resistors', 'capacitors']) {
            const expected = measured.summary?.[key], actual = evidence.summary?.[key];
            if (!Number.isSafeInteger(expected) || expected < 0 || actual !== expected)
                throw new Error(`PEX inventory mismatch for ${key}: measured ${expected}, replayed ${actual}`);
        }
    }
    const config = request.scanLibcharConfig;
    if (!config || !Array.isArray(config.cells) || config.cells.length !== 1 || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(top) || request.requiredExtractionScope !== 'parasitic-rc')
        throw new Error('Invalid frozen characterization profile');
    const cell = config.cells[0];
    if (!cell || !Array.isArray(cell.inputs) || typeof cell.output !== 'string' || typeof cell.power !== 'string' || typeof cell.ground !== 'string' || typeof cell.function !== 'string' || !cell.truthTable)
        throw new Error('Explicit cell semantics required');
    const semanticPorts = [...cell.inputs, cell.output, cell.power, cell.ground, ...Object.keys(cell.bodyPins ?? {})];
    if (cell.inputs.length === 0) {
        const constant = cell.truthTable as Record<string, unknown>;
        if (semanticPorts.length !== 3 || !['0', '1'].includes(cell.function) || !constant || Object.keys(constant).length !== 1 || !Object.hasOwn(constant, '') || constant[''] !== Number(cell.function))
            throw new Error('Static zero-input cell requires exactly output/power/ground and one constant truth-table state');
    }
    if (!semanticPorts.includes(substrate) || semanticPorts.some((p: unknown) => typeof p !== 'string' || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(p)) || new Set(semanticPorts).size !== semanticPorts.length || !Array.isArray(evidence.ports) || evidence.ports.length !== semanticPorts.length || new Set(evidence.ports).size !== semanticPorts.length || semanticPorts.some((p: string) => !evidence.ports.includes(p)))
        throw new Error('PEX ports do not match the explicit frozen cell semantics');
    const extractedRef = { path: extractedPath, sha256: hash(extracted) }, evidenceRef = { path: evidencePath, sha256: hash(evidenceBytes) };
    return { ...request, gds, extractedNetlist: extractedRef, extractionEvidence: evidenceRef, scanLibcharConfig: { ...config, lef, models, modelEntry, cells: [{ ...cell, name: top, netlist: extractedRef }] } };
}
/** Defense in depth for a server-verified successful PV artifact before starting PEX. */
export function verifyCharPvSummary(bytes: Buffer, gdsSha256: string, ports: string[]): void {
    const p = JSON.parse(bytes.toString('utf8')), d = p.drc, l = p.lvs, n = l?.named_ports;
    if (!/^[a-f0-9]{64}$/.test(gdsSha256) || p.schema_version !== 2 || p.pass !== true || p.overall_status !== 'PASS' || d?.pass !== true || d.gds_sha256 !== gdsSha256 || d.coverage_schema !== 'sky130.open-pdk-drc.v2' || l?.pass !== true || l.status !== 'PASS' || n?.pass !== true || !['missing', 'extra', 'disconnected'].every(k => Array.isArray(n[k]) && n[k].length === 0) || !Array.isArray(n.expected) || new Set(ports).size !== ports.length || n.expected.length !== ports.length || ports.some(x => !n.expected.includes(x)) || !Array.isArray(d.decks) || d.decks.length !== 2)
        throw new Error('Successful candidate-bound PV and exact named ports are required for PEX');
    const binding = l.pin_bindings;
    if (!binding || binding.pass !== true || binding.policy !== 'exact top port correspondence; symmetric alternate mappings fail closed' || !Array.isArray(binding.mismatches) || binding.mismatches.length || !Array.isArray(binding.pairs) || binding.pairs.length !== ports.length || ports.some((port: string) => binding.pairs.filter((pair: unknown) => Array.isArray(pair) && pair.length === 3 && typeof pair[0] === 'string' && typeof pair[1] === 'string' && pair[0].toLowerCase() === port.toLowerCase() && pair[1].toLowerCase() === port.toLowerCase() && pair[2] === 'Match').length !== 1))
        throw new Error('Exact LVS top-port correspondence is required for PEX');
    for (const [i, id] of ['sky130A_mr', 'sky130A_feol'].entries()) {
        const deck = d.decks[i];
        if (deck?.id !== id || deck.status !== 'PASS' || deck.marker_count !== 0 || JSON.stringify(deck.groups) !== JSON.stringify(['FEOL', 'BEOL', 'OFFGRID']) || !/^[a-f0-9]{64}$/.test(deck.deck_sha256) || !/^[a-f0-9]{64}$/.test(deck.report_sha256))
            throw new Error('Incomplete PV DRC evidence for PEX');
    }
}
