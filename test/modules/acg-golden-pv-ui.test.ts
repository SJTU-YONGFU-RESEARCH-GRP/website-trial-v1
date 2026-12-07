import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { DtcoGoldenPvEvidence } from '../../src/pages/dtco/DtcoGoldenPvEvidence';
import { resultViews } from '../../src/pages/dtco/resultViewHelpers';
import type { AcgGoldenPvView } from '../../shared/contracts/acgGoldenPv';
const missing: AcgGoldenPvView = { available: false, reason: 'Test-only missing immutable receipt', scope: 'checker-regression-official-controls', eligibleForCandidateQualification: false, cells: [] };
describe('golden PV regression inspection', () => {
  it('renders missing and malformed three-control evidence as unavailable without green defaults', () => {
    for (const evidence of [missing, { ...missing, available: true, reason: null }]) {
      const html = renderToStaticMarkup(createElement(DtcoGoldenPvEvidence, { evidence }));
      expect(html).toContain('Unavailable:'); expect(html).not.toContain('<td>PASS</td>');
      expect(html).toContain('does not qualify generated candidates');
      expect(resultViews([], [], [], [], evidence)[0].status).toBe('Unavailable');
    }
  });
  it('keeps checker regression an independent option in the single Results model', () => {
    const rows = resultViews([], [], [], [], missing);
    expect(rows).toHaveLength(1); expect(rows[0]).toMatchObject({ id: 'golden-pv-regression', source: 'golden-pv', candidate: 'Official controls · separate from generated candidates' });
    expect(rows[0].native).toBeUndefined(); expect(rows[0].saved).toBeUndefined();
  });
});
