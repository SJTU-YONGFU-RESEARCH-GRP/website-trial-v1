/** Bound per-request inspection I/O while retaining database ordering and owner-bound closures. */
export async function inspectWorkflowsInOrder<T, R>(rows: readonly T[], inspect: (row: T) => Promise<R>): Promise<R[]> {
  const results = new Array<R>(rows.length);
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(4, rows.length) }, async () => {
    while (next < rows.length) {
      const index = next++;
      results[index] = await inspect(rows[index]);
    }
  }));
  return results;
}
