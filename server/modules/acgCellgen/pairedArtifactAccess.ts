import type { FastifyRequest } from 'fastify';
import type { ArtifactRecordV1 } from '../../../shared/contracts/v1.ts';
import type { Repositories } from '../../app/db/repositories.ts';
import type { StorageService } from '../../app/storage/storage.ts';
import { ApiError } from '../../app/api/errors.ts';
import { readPairedRun } from './pairedReadModel.ts';
/** Paired artifacts are private to the currently authorized owner and their verified journal. */
export async function assertPairedArtifactAccess(request: FastifyRequest, repos: Repositories, storage: StorageService, artifact: ArtifactRecordV1): Promise<void> {
    const denied = () => new ApiError(404, 'NOT_FOUND', 'Paired artifact not found.');
    const userId = request.edaUser?.id;
    const authorized = () => {
        const user = userId && repos.users.get(userId);
        return !!request.edaSessionId && !!user && user.id === artifact.ownerId && user.enabled && !user.deletedAt && user.allowedModules.includes('acg') && user.allowedModules.includes('dtco');
    };
    const snapshot = JSON.stringify(artifact);
    if (!authorized())
        throw denied();
    const row = (repos.database.sqlite.prepare('SELECT run_id FROM acg_paired_ibex_branches WHERE job_id=?').get(artifact.jobId) ?? repos.database.sqlite.prepare('SELECT run_id FROM acg_paired_staged_enrollments WHERE controller_job_id=?').get(artifact.jobId)) as {
        run_id: string;
    } | undefined;
    const run = row && await readPairedRun(repos, storage, artifact.ownerId, row.run_id);
    if (!run?.branches.some(branch => branch.result?.artifacts.some(a => a.id === artifact.id && a.role === artifact.role && a.sha256 === artifact.sha256 && a.sizeBytes === artifact.sizeBytes)) || !authorized() || JSON.stringify(repos.artifacts.get(artifact.id)) !== snapshot)
        throw denied();
}
