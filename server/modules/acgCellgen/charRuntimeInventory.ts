import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import { verifiedFile } from './diagnosticConfig.ts';
import type { GenerationSource } from './generationInputs.ts';
const execute = promisify(execFile);
/** Re-observe a locked research host closure. This is not a hermetic or signoff attestation. */
export async function verifyObservedCharRuntime(inventory: GenerationSource, generator: GenerationSource, interpreter: string): Promise<void> {
    const expected = await verifiedFile(inventory), spec = JSON.parse(expected.toString('utf8'));
    await verifiedFile(generator);
    if (spec.schemaVersion !== 'acg.observed-char-runtime.v1' || spec.qualification !== 'OBSERVED_RESEARCH_ONLY' || spec.generator?.path !== generator.path || spec.generator?.sha256 !== generator.sha256 || spec.interpreter?.path !== interpreter || !path.isAbsolute(interpreter) || !Array.isArray(spec.unresolvedLibraries) || spec.unresolvedLibraries.length)
        throw new Error('Invalid observed characterization closure');
    const resolved = await fs.realpath(interpreter), bytes = await fs.readFile(resolved);
    if (resolved !== spec.interpreter.resolvedPath || createHash('sha256').update(bytes).digest('hex') !== spec.interpreter.sha256)
        throw new Error('Characterization interpreter changed');
    const temp = await fs.mkdtemp(path.join(os.tmpdir(), 'acg-runtime-check-'));
    try {
        await execute(interpreter, [generator.path, path.join(temp, 'inventory')], { timeout: 180000, maxBuffer: 1024 * 1024, env: { PATH: '/usr/local/bin:/usr/bin:/bin', HOME: '/tmp', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' } });
        const actual = await fs.readFile(path.join(temp, 'inventory/inventory.json'));
        if (createHash('sha256').update(actual).digest('hex') !== inventory.sha256)
            throw new Error('Observed characterization runtime changed');
    }
    finally {
        await fs.rm(temp, { recursive: true, force: true });
    }
}
/** Recheck all files and membership in an explicitly pinned, observed research runtime. */
export async function verifyObservedRuntime(inventory: GenerationSource, verifier: GenerationSource, interpreter: string): Promise<void> {
    const raw = await verifiedFile(inventory), spec = JSON.parse(raw.toString('utf8'));
    await verifiedFile(verifier);
    if (spec.qualification !== 'OBSERVED_RESEARCH_ONLY' || !spec.interpreter || spec.interpreter.path !== interpreter || !path.isAbsolute(interpreter) || !Array.isArray(spec.unresolvedLibraries) || spec.unresolvedLibraries.length)
        throw new Error('Invalid observed runtime inventory');
    const resolved = await fs.realpath(interpreter);
    if (resolved !== spec.interpreter.resolvedPath || createHash('sha256').update(await fs.readFile(resolved)).digest('hex') !== spec.interpreter.sha256)
        throw new Error('Observed runtime interpreter changed');
    const timeout = 180000;
    let stdout: string;
    try {
        ({ stdout } = await execute(interpreter, [verifier.path, '--inventory', inventory.path, '--sha256', inventory.sha256], {
            timeout, maxBuffer: 4 * 1024 * 1024,
            env: { PATH: '/usr/local/bin:/usr/bin:/bin', HOME: '/tmp', LANG: 'C.UTF-8', LC_ALL: 'C.UTF-8' },
        }));
    } catch (error) {
        const failure = error as { killed?: boolean; signal?: string; code?: string | number; stdout?: string; stderr?: string };
        let reason = failure.stderr?.trim() || `exit ${failure.code ?? failure.signal ?? 'unknown'}`;
        try {
            const report = JSON.parse(failure.stdout || '{}');
            if (report.issues?.length) reason = JSON.stringify(report.issues[0]);
        } catch { /* The verifier may exit before emitting its JSON report. */ }
        if (failure.killed && failure.signal === 'SIGTERM') reason = `timed out after ${timeout / 1000}s`;
        throw new Error(`Runtime inventory ${inventory.sha256}: ${reason.slice(0, 300)}`);
    }
    const proof = JSON.parse(stdout);
    if (proof.schemaVersion !== 'acg.observed-runtime-verification.v1' || proof.qualification !== 'OBSERVED_RESEARCH_ONLY' || proof.accepted !== true || proof.inventorySha256 !== inventory.sha256 || !Number.isSafeInteger(proof.checkedFileCount) || proof.checkedFileCount < 1 || !Array.isArray(proof.issues) || proof.issues.length)
        throw new Error('Observed runtime verification failed');
    // Detect a replacement of either verification input while the verifier was running.
    await Promise.all([verifiedFile(inventory), verifiedFile(verifier)]);
}
