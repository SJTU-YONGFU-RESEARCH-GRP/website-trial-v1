import type { AcgWorkflowAttempt, AcgWorkflowCancellation } from '../../../shared/contracts/acgCellgen';
/** Request state belongs to this workflow and the current signed-in owner. */
export async function requestCellWorkflowCancellation(options: {
  id: string; current(): boolean;
  cancel(id: string): Promise<{data: AcgWorkflowCancellation}>;
  read(): Promise<{data: AcgWorkflowAttempt[]}>;
  accept(rows: AcgWorkflowAttempt[]): void; report(message: string | null): void;
}): Promise<void> {
  if (!options.current()) return;
  try {
    const { data } = await options.cancel(options.id);
    if (!options.current()) return;
    if (data.id !== options.id || typeof data.cancelRequested !== 'boolean') throw new Error('Cancellation response did not match this workflow.');
    try {
      const result = await options.read();
      if (options.current()) { options.accept(result.data); options.report(null); }
    } catch {
      if (options.current()) options.report(data.cancelRequested ? 'Cancellation recorded; refresh Results to reload this workflow.' : 'Workflow status returned; refresh Results to reload this workflow.');
    }
  } catch (reason) {
    if (options.current()) options.report(reason instanceof Error ? reason.message : String(reason));
  }
}
