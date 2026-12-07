/** Synchronous owner fence also covers responses resolving before effect cleanup runs. */
export class CellArchitectureOwnerFence {
  private generation = 0;
  constructor(private owner: string | undefined) {}
  select(owner: string | undefined): number { if (owner !== this.owner) { this.owner = owner; this.generation++; } return this.generation; }
  current(generation: number): boolean { return generation === this.generation; }
}

/** Retry transient errors with one request at a time; regression verification is never polled. */
export function pollCellWorkflows<T>(options: { read(signal: AbortSignal): Promise<T>; accept(value: T): void; reject(error: unknown): void; active(value: T): boolean; current(): boolean; delayMs?: number }): () => void {
  const controller = new AbortController(); let timer: ReturnType<typeof setTimeout> | undefined;
  const valid = () => !controller.signal.aborted && options.current();
  const schedule = () => { if (valid()) timer = setTimeout(() => { void poll(); }, options.delayMs ?? 3000); };
  const poll = async () => {
    let again = true;
    try { const value = await options.read(controller.signal); if (!valid()) return; options.accept(value); again = options.active(value); }
    catch (error) { if (!valid()) return; options.reject(error); }
    if (again) schedule();
  };
  schedule();
  return () => { controller.abort(); clearTimeout(timer); };
}
