import {createElement} from 'react';import {renderToStaticMarkup} from 'react-dom/server';import {expect,it} from 'vitest';
import {DtcoCellInteractionEvidence,DtcoCellInteractionSummary} from '../../src/pages/dtco/DtcoCellInteractionEvidence';
import {interactionMetrics} from '../../server/modules/acgCellgen/cellInteractionView';import {interactionPoints} from './cell-interaction-fixture';
import type {AcgCellInteraction} from '../../shared/contracts/acgCellInteraction';
const e:AcgCellInteraction={id:'test-only',title:'Fixture interaction',scope:'single-inverter-analytical-distributed-rc',receiptSha256:'a'.repeat(64),supplyVolts:1.8,temperatureC:25,inputSlewSeconds:1.2e-11,outputLoadFarads:8.716644520785195e-15,pointComparisons:80,maxPointRelativeDifference:0,maxPointIndependentRelativeDifference:0,layouts:([7,9] as const).map(height=>({height,sha256:'a'.repeat(64),downloadUrl:'/gds-'+height,previewUrl:'/preview-'+height})),metrics:interactionMetrics(interactionPoints()).metrics,repeatStatus:'exact-numerical-repeat',interactionValidation:'unresolved',wholeChipInteraction:'pending',notice:'Fixture only: single inverter, analytical distributed RC; effect qualification unresolved.',artifacts:[]};
it('shows scope without opening details and never maps energy to powerW',()=>{const html=renderToStaticMarkup(createElement(DtcoCellInteractionSummary,{evidence:e}));expect(html).toContain('vth0 × cell height');expect(html).toContain('analytical distributed RC');expect(html).toContain('Whole-chip interaction: pending');expect(html).toContain('energy is in J');expect(html).not.toContain('powerW');});
it('retains both SI paths, raw points and collapsed provenance without significance claims',()=>{const html=renderToStaticMarkup(createElement(DtcoCellInteractionEvidence,{evidence:e}));expect(html).toContain('Direct contrast');expect(html).toContain('Independent contrast');expect(html).toContain('SI unit');expect(html).toContain('rise energy');expect(html).toContain('uncertainty and statistical significance were not evaluated');expect(html).toContain('<details>');expect(html).not.toContain('<details open');expect(html).not.toContain('fmax');});

// Shared Results integration fixture; no platform/native run is synthesized.
import {DtcoResults} from '../../src/pages/dtco/DtcoResults';
import {resultViews} from '../../src/pages/dtco/resultViewHelpers';
import {vi} from 'vitest';
vi.mock('../../src/hooks/usePlotlyChart',()=>({usePlotlyChart:()=>({current:null})}));
it('uses the existing result selector/comparison with permanent warning and default closed details',()=>{
const views=resultViews([],[],[],[],undefined,[],[],[e]);expect(views[0].interaction).toBe(e);expect(views[0].paired).toBeUndefined();
const html=renderToStaticMarkup(createElement(DtcoResults,{rows:[],selectedIds:['interaction:test-only'],onSelect(){},active:true,cellInteractions:[e]}));
expect((html.match(/<fieldset/g)||[])).toHaveLength(1);expect(html).toContain('Selected result comparison');expect(html).toContain('Whole-chip interaction: pending');expect(html.indexOf('Whole-chip interaction: pending')).toBeLessThan(html.indexOf('<details'));expect(html).toContain('<details class="dtco-combined-details">');expect(html).not.toContain('dtco-combined-details" open');expect(html).toContain('jobs-notice--warning');expect(html).not.toContain('Power (W): 0');expect(html).toContain('/gds-7');expect(html).toContain('/gds-9');
});
