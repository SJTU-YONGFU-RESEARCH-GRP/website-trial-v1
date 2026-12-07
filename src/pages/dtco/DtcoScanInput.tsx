import { useState, type FormEvent } from "react";
import { scanGridSteps, validateDtcoScan } from "../../../shared/contracts/dtcoScan";
import type { DtcoScanLock, DtcoScanRequest, DtcoScanValidation } from "../../../shared/contracts/dtcoScan";

export interface DtcoScanInputProps {
  lock: DtcoScanLock | null;
  unavailableReason?: string;
  busy?: boolean;
  onSubmit(request: DtcoScanRequest): void;
}

/** Parse comma-separated values without silently discarding missing entries. */
export function parseScanList(text: string): number[] {
  return text.split(",").map(value => value.trim() === "" ? NaN : Number(value.trim()));
}

/** The same authoritative contract used by the backend determines whether to submit. */
export function validateScanInput(lock: DtcoScanLock, widths: string, lengths: string, seeds: string): DtcoScanValidation {
  return validateDtcoScan(lock, { widthsUm: parseScanList(widths), lengthsUm: parseScanList(lengths), seeds: parseScanList(seeds) });
}

function ScanForm({ lock, busy, onSubmit }: { lock: DtcoScanLock; busy: boolean; onSubmit(request: DtcoScanRequest): void }): JSX.Element {
  const [widths, setWidths] = useState(() => lock.defaultAxes.widthsUm.join(", "));
  const [lengths, setLengths] = useState(() => lock.defaultAxes.lengthsUm.join(", "));
  const [seeds, setSeeds] = useState("0, 1, 2");
  const [attempted, setAttempted] = useState(false);
  const validation = validateScanInput(lock, widths, lengths, seeds);
  const steps = scanGridSteps(lock);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setAttempted(true);
    if (!busy && validation.ok) onSubmit({ widthsUm: validation.value.widthsUm, lengthsUm: validation.value.lengthsUm, seeds: validation.value.seeds });
  };
  const reset = () => {
    setWidths(lock.defaultAxes.widthsUm.join(", "));
    setLengths(lock.defaultAxes.lengthsUm.join(", "));
    setSeeds("0, 1, 2");
    setAttempted(false);
  };
  return <form onSubmit={submit}>
    <fieldset disabled={busy}>
      <legend>Scan input</legend>
      <p>Lock: {lock.source.ref} · SHA256 <code>{lock.source.hash}</code></p>
      <p>Locked width bounds: {lock.bounds.widthUm.min}–{lock.bounds.widthUm.max} µm · length bounds: {lock.bounds.lengthUm.min}–{lock.bounds.lengthUm.max} µm · width grid: {steps.widthStepUm} µm · length grid: {steps.lengthStepUm} µm · normalized clock period: {lock.normalizedClockPeriodNs} ns</p>
      <p>Exactly 11 widths × 5 lengths × 3 seeds = 165 runs. The initial seeds 0, 1, 2 are a deterministic choice and can be edited.</p>
      <div className="dtco-grid">
        <label>Widths (µm), 11 comma-separated values<input aria-label="Widths (µm)" value={widths} onChange={event => setWidths(event.target.value)} /></label>
        <label>Lengths (µm), 5 comma-separated values<input aria-label="Lengths (µm)" value={lengths} onChange={event => setLengths(event.target.value)} /></label>
        <label>Seeds, 3 comma-separated integers<input aria-label="Seeds" value={seeds} onChange={event => setSeeds(event.target.value)} /></label>
      </div>
      {!validation.ok && attempted ? <div className="jobs-notice jobs-notice--error" role="alert"><strong>Scan input is invalid.</strong><ul>{validation.error.issues.map((issue, index) => <li key={index}>{issue.path}: {issue.message}</li>)}</ul></div> : null}
      <button type="button" className="jobs-secondary-button" onClick={reset}>Reset to lock defaults</button>{" "}
      <button type="submit" className="jobs-primary-button">Submit scan</button>
    </fieldset>
  </form>;
}

/** Each changed lock remounts the form, restoring that lock's authoritative axes. */
export function DtcoScanInput({ lock, unavailableReason, busy = false, onSubmit }: DtcoScanInputProps): JSX.Element {
  if (!lock) return <section aria-label="Scan input"><h3>Scan input</h3>
    <p className="jobs-notice jobs-notice--warning">Authoritative scan lock unavailable{unavailableReason ? `: ${unavailableReason}` : "."}</p>
    <button type="button" className="jobs-primary-button" disabled>Submit scan</button>
  </section>;
  return <section aria-label="Scan input"><h3>Scan input</h3><ScanForm key={JSON.stringify(lock)} lock={lock} busy={busy} onSubmit={onSubmit} /></section>;
}
