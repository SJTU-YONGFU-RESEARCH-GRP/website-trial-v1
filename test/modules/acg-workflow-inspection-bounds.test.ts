import { describe, expect, it } from 'vitest';
import { mkdtemp, open, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';import path from 'node:path';import { createHash } from 'node:crypto';
import { inspectWorkflowsInOrder } from '../../server/modules/acgCellgen/workflowInspection.ts';
import { readProjectionArtifact } from '../../server/modules/acgCellgen/characterizationView.ts';
import { StorageService } from '../../server/app/storage/storage.ts';
import type { ArtifactRecordV1 } from '../../shared/contracts/v1.ts';

describe('workflow inspection resource bounds', () => {
  it('inspects 200 owner-bound rows with at most four active calls and preserves query order', async () => {
    let active = 0, peak = 0;
    const gates: Array<() => void> = [];
    const rows = Array.from({ length: 200 }, (_, id) => ({ id, owner: 'test-owner' }));
    const pending = inspectWorkflowsInOrder(rows, async row => {
      expect(row.owner).toBe('test-owner'); active++; peak = Math.max(peak, active);
      await new Promise<void>(resolve => gates.push(resolve));
      active--; return row.id;
    });
    expect(active).toBe(4);
    for (let batch = 0; batch < 50; batch++) {
      expect(gates.length).toBe(4);
      gates.splice(0).reverse().forEach(release => release());
      await new Promise(resolve => setImmediate(resolve));
    }
    expect(await pending).toEqual(rows.map(row => row.id)); expect(peak).toBe(4); expect(active).toBe(0);
  });
  it('uses actual opened-file size and a fixed bounded read, rejecting tampered sizes and hashes', async () => {
    const root = await mkdtemp(path.join(os.tmpdir(), 'acg-bounded-read-')), storage = new StorageService(root); await storage.initialize();
    const artifact = { relativePath: 'evidence.json', sizeBytes: 2, sha256: createHash('sha256').update('{}').digest('hex') } as ArtifactRecordV1;
    try {
      await writeFile(path.join(root, artifact.relativePath), '{}'); expect((await readProjectionArtifact(storage, artifact)).toString()).toBe('{}');
      const handle = await open(path.join(root, artifact.relativePath), 'r+'); await handle.truncate(100_000_000); await handle.close();
      await expect(readProjectionArtifact(storage, artifact)).rejects.toThrow('size changed');
      await expect(readProjectionArtifact(storage, { ...artifact, sizeBytes: 100_000_000 })).rejects.toThrow('projection limit');
      await writeFile(path.join(root, artifact.relativePath), '{'); await expect(readProjectionArtifact(storage, artifact)).rejects.toThrow('size changed');
      await writeFile(path.join(root, artifact.relativePath), '[]'); await expect(readProjectionArtifact(storage, artifact)).rejects.toThrow('Evidence changed');
      await expect(readProjectionArtifact(storage, { ...artifact, sizeBytes: -1 })).rejects.toThrow('projection limit');
    } finally { await rm(root, { recursive: true, force: true }); }
  });
});
