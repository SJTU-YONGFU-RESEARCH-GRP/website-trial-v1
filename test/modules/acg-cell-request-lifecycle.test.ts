import { afterEach, describe, expect, it, vi } from 'vitest';
import { CellArchitectureOwnerFence, pollCellWorkflows } from '../../src/pages/dtco/cellArchitectureRequests';
afterEach(() => vi.useRealTimers());
describe('owner-scoped cell workflow requests', () => {
  it('retries after a transient failure, never overlaps a pending poll, then stops at terminal data', async () => {
    vi.useFakeTimers();let complete!: (value: string[]) => void;
    const read = vi.fn().mockRejectedValueOnce(Error('temporary network failure')).mockImplementationOnce(() => new Promise<string[]>(resolve => { complete = resolve; }));
    const accept = vi.fn(), reject = vi.fn();
    const stop = pollCellWorkflows({ read, accept, reject, active: rows => rows.includes('running'), current: () => true, delayMs: 10 });
    await vi.advanceTimersByTimeAsync(10);expect(reject).toHaveBeenCalledTimes(1);expect(read).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(10);expect(read).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(100);expect(read).toHaveBeenCalledTimes(2);
    complete(['awaiting-qualification']);await vi.advanceTimersByTimeAsync(100);expect(accept).toHaveBeenCalledWith(['awaiting-qualification']);expect(read).toHaveBeenCalledTimes(2);stop();
  });
  it('discards deferred prior-owner responses even before effect cleanup and when switching back to the same owner', async () => {
    vi.useFakeTimers();const fence = new CellArchitectureOwnerFence('owner-a'), a = fence.select('owner-a');
    let complete!: (value: string[]) => void;const accept = vi.fn(), reject = vi.fn();
    const stop = pollCellWorkflows({ read: () => new Promise<string[]>(resolve => { complete = resolve; }), accept, reject, active: () => true, current: () => fence.current(a), delayMs: 10 });
    await vi.advanceTimersByTimeAsync(10);const b = fence.select('owner-b');expect(fence.current(a)).toBe(false);expect(fence.current(b)).toBe(true);
    complete(['private-owner-a-result']);await vi.advanceTimersByTimeAsync(100);expect(accept).not.toHaveBeenCalled();expect(reject).not.toHaveBeenCalled();
    const nextA = fence.select('owner-a');expect(fence.current(a)).toBe(false);expect(fence.current(b)).toBe(false);expect(fence.current(nextA)).toBe(true);stop();
  });
});
