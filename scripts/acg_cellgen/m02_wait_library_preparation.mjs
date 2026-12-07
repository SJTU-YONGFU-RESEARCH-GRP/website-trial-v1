import { setTimeout as delay } from 'node:timers/promises';

const terminal = new Set(['constructed', 'blocked', 'failed', 'cancelled']);

export function preparationProgressQuery(sqlite) {
  return sqlite.prepare(`SELECT i.master, i.status AS itemStatus, i.workflow_id, s.kind,
      s.status AS stageStatus, s.job_id, j.status AS jobStatus, j.current_step_id, step.step_key AS stepKey, step.status AS stepStatus, j.progress, i.issue,
      COALESCE(j.error_json, s.error_json) AS errorJson
    FROM acg_library_preparations p
    JOIN acg_library_preparation_items i ON i.preparation_id = p.id
    LEFT JOIN acg_cellgen_workflows w ON w.id = i.workflow_id AND w.owner_id = p.owner_id
    LEFT JOIN acg_cellgen_stages s ON s.workflow_id = w.id
    LEFT JOIN jobs j ON j.id = s.job_id AND j.owner_id = p.owner_id
    LEFT JOIN job_steps step ON step.id = j.current_step_id AND step.job_id = j.id
    WHERE p.owner_id = ? AND p.id = ?
    ORDER BY i.master, s.ordinal`);
}

// Each master runs its stages in ordinal order. A preparing stage can own a queued job.
export function summarizePreparation(stages) {
  const cells = new Map();
  for (const row of stages) {
    if (!cells.has(row.master)) {
      cells.set(row.master, { master: row.master, status: row.itemStatus, completedStages: 0,
        currentStage: null, jobStatus: null, jobId: null, issue: row.issue ?? null });
    }
    const cell = cells.get(row.master);
    if (row.stageStatus === 'succeeded') {
      cell.completedStages += 1;
    } else if (row.kind && !cell.currentStage) {
      cell.currentStage = row.kind;
      cell.jobStatus = row.jobStatus;
      cell.jobId = row.job_id;
      if (row.stepKey) cell.step = { key: row.stepKey, status: row.stepStatus };
      cell.issue = row.issue ?? cell.issue;
      if (row.errorJson) cell.error = JSON.parse(row.errorJson);
    }
  }
  return [...cells.values()];
}

export function preparationFailureDetails(receipt) {
  const { preparation, diagnostics, observation } = receipt;
  const stages = [];
  for (const item of preparation.items) {
    for (const stage of item.childStages ?? []) {
      if (['failed', 'cancelled', 'interrupted'].includes(stage.status) || stage.errorCode || stage.errorMessage) {
        stages.push({ master: item.master, workflowId: item.childWorkflowId, stage: stage.kind, status: stage.status,
          jobId: stage.jobId ?? null, code: stage.errorCode, message: stage.errorMessage });
      }
    }
  }
  return {
    preparationId: preparation.id, status: preparation.status, stages,
    items: preparation.items.filter(item => item.issue).map(({ master, issue }) => ({ master, issue })),
    validation: (diagnostics?.itemDiagnostics ?? []).filter(item => item.error).map(({ master, error }) => ({ master, error })),
    coordinator: diagnostics?.coordinatorFailures ?? [],
    assemblyError: diagnostics?.assemblyError ?? null,
    resolutionError: diagnostics?.resolutionError ?? null,
    observation: observation ?? null,
  };
}

export async function waitForPreparation(inspect, idleLimitMs, now = Date.now, sleep = delay) {
  let previous;
  let changedAt = now();
  for (;;) {
    const { status, settled, progress } = inspect();
    if (settled ?? terminal.has(status)) return { status, idleTimeout: false };
    const signature = JSON.stringify([status, progress]);
    if (signature !== previous) {
      previous = signature;
      changedAt = now();
    }
    if (now() - changedAt >= idleLimitMs) return { status, idleTimeout: true };
    await sleep(1000);
  }
}
