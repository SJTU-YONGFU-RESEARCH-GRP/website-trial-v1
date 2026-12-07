import { useCallback, useEffect, useRef, useState } from "react";
import { apiJsonBody, apiRequest } from "../../api/client";
import type { DtcoScanRun } from "./DtcoScanResults";
import type { DtcoScanLock, DtcoScanRequest } from "../../../shared/contracts/dtcoScan";

export interface DtcoScanOptions {
  available: boolean;
  reason: string | null;
  lock: DtcoScanLock | null;
  lockDigest: string | null;
}

export interface DtcoScanHistoryItem { id: string; status: string; createdAt: string }
export interface DtcoScanDetail { id: string; status: string; runs: DtcoScanRun[] }
export function useDtcoScan(readOnly: boolean, resultsActive = false) {
  const [options, setOptions] = useState<DtcoScanOptions | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedScanId, setSelectedScanId] = useState<string | null>(null);
  const [history, setHistory] = useState<DtcoScanHistoryItem[]>([]);
  const [detail, setDetail] = useState<DtcoScanDetail | null>(null);
  const [details, setDetails] = useState<Record<string, DtcoScanDetail>>({});
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const [cancelling, setCancelling] = useState(false);
  const [revision, setRevision] = useState(0);
  const controller = useRef<AbortController | null>(null);
  const pending = useRef<{ key: string; body: string } | null>(null);
  const inFlight = useRef(false);
  useEffect(() => {
    const next = new AbortController();
    controller.current = next;
    void apiRequest<DtcoScanOptions>("/dtco/scan/options", { signal: next.signal }).then(result => {
      if (!next.signal.aborted) setOptions(result.data);
    }).catch(reason => {
      if (!next.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => { if (!next.signal.aborted) setLoading(false); });
    return () => { next.abort(); controller.current = null; };
  }, []);
  useEffect(() => {
    if (!resultsActive) return;
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = async () => {
      try {
        const result = await apiRequest<DtcoScanHistoryItem[]>("/dtco/scans", { signal: abort.signal });
        if (abort.signal.aborted) return;
        setHistory(result.data);
        setSelectedScanId(current => current ?? result.data[0]?.id ?? null);
        setHistoryError(null);
      } catch {
        if (!abort.signal.aborted) setHistoryError("Scan history could not be loaded.");
      } finally {
        if (!abort.signal.aborted) timer = setTimeout(() => { void refresh(); }, 5000);
      }
    };
    void refresh();
    return () => { abort.abort(); if (timer) clearTimeout(timer); };
  }, [resultsActive, revision]);
  useEffect(() => {
    if (!resultsActive || !selectedScanId) { setDetail(null); return; }
    const abort = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    setDetail(null);
    const refresh = async () => {
      try {
        const result = await apiRequest<DtcoScanDetail>(`/dtco/scans/${encodeURIComponent(selectedScanId)}`, { signal: abort.signal });
        if (!abort.signal.aborted) { setDetail(result.data); setDetailError(null); }
      } catch { if (!abort.signal.aborted) setDetailError("Scan details could not be loaded."); }
      finally { if (!abort.signal.aborted) timer = setTimeout(() => { void refresh(); }, 5000); }
    };
    void refresh();
    return () => { abort.abort(); if (timer) clearTimeout(timer); };
  }, [resultsActive, selectedScanId, revision]);
  useEffect(() => {
    if (!resultsActive || !history.length) return;
    const abort = new AbortController();
    void Promise.allSettled(history.map(async item => {
      const result = await apiRequest<DtcoScanDetail>(`/dtco/scans/${encodeURIComponent(item.id)}`, { signal: abort.signal });
      if (!abort.signal.aborted) setDetails(current => ({ ...current, [item.id]: result.data }));
    })).then(results => { if (!abort.signal.aborted && results.some(result => result.status === "rejected")) setDetailError("One or more scan reports could not be loaded."); });
    return () => abort.abort();
  }, [resultsActive, history]);
  const submit = useCallback(async (request: DtcoScanRequest): Promise<string | null> => {
    const signal = controller.current?.signal;
    if (!signal || signal.aborted || readOnly || inFlight.current || !options?.available || !options.lock || !options.lockDigest) return null;
    const body = apiJsonBody({ request, lockDigest: options.lockDigest });
    if (pending.current && pending.current.body !== body) {
      setError("A previous submission may still be pending. Retry with the same input to avoid creating a duplicate scan.");
      return null;
    }
    const attempt = pending.current ?? { key: crypto.randomUUID(), body };
    pending.current = attempt;
    inFlight.current = true;
    setBusy(true);
    setError(null);
    try {
      const result = await apiRequest<{ id: string }>("/dtco/scans", {
        method: "POST", body: apiJsonBody({ request, lockDigest: options.lockDigest, submissionKey: attempt.key }), signal,
      });
      if (signal.aborted) return null;
      pending.current = null;
      setSelectedScanId(result.data.id);
      setRevision(value => value + 1);
      return result.data.id;
    } catch (reason) {
      if (!signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
      return null;
    } finally {
      inFlight.current = false;
      if (!signal.aborted) setBusy(false);
    }
  }, [options, readOnly]);
  const cancel = async (targetId = selectedScanId) => {
    const signal = controller.current?.signal;
    if (readOnly || cancelling || !signal || signal.aborted || !targetId || !["queued", "running"].includes(details[targetId]?.status ?? (detail?.id === targetId ? detail.status : ""))) return;
    setCancelling(true); setCancelError(null);
    try {
      await apiRequest(`/dtco/scans/${encodeURIComponent(targetId)}/cancel`, { method: "POST", signal });
      if (!signal.aborted) setRevision(value => value + 1);
    } catch (reason) { if (!signal.aborted) setCancelError(reason instanceof Error ? reason.message : "Cancellation failed"); }
    finally { if (!signal.aborted) setCancelling(false); }
  };
  const readError = [historyError, detailError, cancelError].filter(Boolean).join(" ") || null;
  return { refresh: () => setRevision(value => value + 1), options, loading, busy, error, selectedScanId, setSelectedScanId, history, detail, details, readError, submit, cancel, cancelling };
}
