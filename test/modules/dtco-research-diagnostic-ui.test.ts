import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,it,vi} from 'vitest';
import {DtcoResults} from '../../src/pages/dtco/DtcoResults';
import {resultViews} from '../../src/pages/dtco/resultViewHelpers';
import type {AcgResearchDiagnostic} from '../../shared/contracts/acgResearchDiagnostic';
vi.mock('../../src/hooks/usePlotlyChart',()=>({usePlotlyChart:()=>({current:null})}));
/** Synthetic projection fixture, never native evidence. */
const evidence:AcgResearchDiagnostic={id:'test-only',title:'Test-only physical escapes',scope:'six-physical-signal-escapes',status:'SCOPED_PHYSICAL_PASS',receiptSha256:'a'.repeat(64),gdsSha256:'b'.repeat(64),sourceReferenceSha256:'c'.repeat(64),signals:6,drc:[{deck:'mr',markerCount:0,reportSha256:'d'.repeat(64)},{deck:'feol',markerCount:0,reportSha256:'e'.repeat(64)}],lvs:{ports:['D0','D1','GATE_N0','GATE_N1','Q0','Q1','VDD','VSS'],exactPinBindings:true,missing:0,extra:0,disconnected:0},artifacts:[{role:'gds',sha256:'b'.repeat(64),sizeBytes:10,downloadUrl:'/api/acg-cellgen/research-diagnostics/test-only/artifacts/gds'}],previewUrl:'/api/acg-cellgen/research-diagnostics/test-only/preview',eligibleForPlacement:false,eligibleForFlow:false,admittedSymmetryX:false,scopeNotice:'Research physical diagnostic only; no full-flow qualification.'};
it('uses one Results collection, real catalog URLs and collapsed detail with no fabricated metrics',()=>{
  const views=resultViews([],[],[],[],undefined,[],[evidence]);expect(views).toHaveLength(1);expect(views[0].diagnostic).toBe(evidence);expect(views[0].saved).toBeUndefined();
  const html=renderToStaticMarkup(createElement(DtcoResults,{rows:[],researchDiagnostics:[evidence],selectedIds:['diagnostic:test-only'],onSelect(){},active:true}));
  expect((html.match(/<fieldset/g)||[])).toHaveLength(1);
  expect(html).toContain('six physical signal escapes');expect(html).toContain('strict LVS: 8 exact port mappings');
  expect(html).toContain(evidence.previewUrl);expect(html).toContain(evidence.artifacts[0].downloadUrl);
  expect(html).toContain('PPA: unavailable');expect(html).toContain('Flow / library eligibility: false.');
  expect(html).toMatch(/<details class="dtco-combined-details">/);expect(html).not.toContain('fmaxMHz');
});
