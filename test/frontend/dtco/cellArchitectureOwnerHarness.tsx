// Test-only harness exercises the real hook; no native workflow is claimed.
import { createElement, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { useDtcoCellArchitecture } from '../../../src/pages/dtco/useDtcoCellArchitecture';
export function mountOwnerHarness(host: HTMLElement) {
  function Harness() {
    const [owner, setOwner] = useState('test-owner-a'), [submitted, setSubmitted] = useState<string | null | undefined>();
    const state = useDtcoCellArchitecture(owner);
    return createElement('section', { 'aria-label': 'Owner lifecycle test harness' },
      createElement('button', { onClick: () => setOwner('test-owner-b') }, 'Switch test owner'),
      createElement('button', { onClick: () => { void state.submit({ cell_height_tracks: 7, vth0Scale: 1, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: 'fold' }).then(setSubmitted); } }, 'Submit test request'),
      createElement('pre', { 'aria-label': 'Owner request state' }, JSON.stringify({ owner, workflowIds: state.workflows.map(row => row.id), catalogAvailable: state.experimentalOptions?.available ?? false, submitted: submitted ?? null, submitting: state.submitting, error: state.submissionError })));
  }
  const root = createRoot(host); root.render(createElement(Harness)); return () => root.unmount();
}
