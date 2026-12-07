import type {DtcoSampledLayout} from '../../../shared/contracts/dtcoSampledLayout';
import type {AcgCellInteraction} from '../../../shared/contracts/acgCellInteraction';
import type { AcgResearchDiagnostic } from '../../../shared/contracts/acgResearchDiagnostic';
import type { AcgPairedReadRun, AcgPairedReadBranch } from '../../../shared/contracts/acgPairedIbex';
import { normalizeGoldenPv } from './goldenPvHelpers';
import type { AcgGoldenPvView } from '../../../shared/contracts/acgGoldenPv';
import type { DtcoSavedResult } from './unifiedResultHelpers';
import { isSelectionResult } from './unifiedResultHelpers';
import { measurementMode } from './resultHelpers';
import type { CellArchitectureResult } from './cellArchitectureHelpers';
import type { DtcoScanDetail, DtcoScanHistoryItem } from './useDtcoScan';
import type { DtcoPipelineEntry } from './DtcoPipelineResults';
export type ScanResultEntry = DtcoScanHistoryItem & { detail?: DtcoScanDetail };
export interface ResultView {
  id: string; name: string; candidate: string; source: string; scope: string; conditions: string; status: string;
  sampledLayout?: DtcoSampledLayout; interaction?: AcgCellInteraction; diagnostic?: AcgResearchDiagnostic; paired?: { run: AcgPairedReadRun; branch: AcgPairedReadBranch }; goldenPv?: AcgGoldenPvView; saved?: DtcoSavedResult; native?: CellArchitectureResult; scan?: ScanResultEntry; pipeline?: DtcoPipelineEntry;
}
function bufferGridLabel(grid: DtcoSampledLayout['bufferGrid']): string {
  if (!grid) return '';
  const load = ' · BUF loads ' + grid.loadFf.join(', ') + ' fF';
  return grid.inputSlewPs ? load + ' · input slew ' + grid.inputSlewPs.join(', ') + ' ps' : load;
}
const routingPolicyLabels = {
  default: 'Default routing capacity',
  'standard-clock': 'Standard clock routing rules',
  'full-capacity': 'Full routing capacity',
  'full-capacity-clock-met2': 'Full routing capacity · Clock layers met2–met5',
};

export function resultViews(saved: DtcoSavedResult[], native: readonly CellArchitectureResult[], scans: ScanResultEntry[], pipelines: DtcoPipelineEntry[], goldenPv?: AcgGoldenPvView, pairedRuns: AcgPairedReadRun[] = [], diagnostics: AcgResearchDiagnostic[] = [], interactions: AcgCellInteraction[] = [], layouts: DtcoSampledLayout[] = []): ResultView[] {
  if (goldenPv) goldenPv = normalizeGoldenPv(goldenPv);
  return [
    ...layouts.map(layout => ({
      id: 'sampled-layout:' + layout.id, name: 'Ibex ' + layout.point + ' · seed ' + layout.seed + bufferGridLabel(layout.bufferGrid),
      candidate: layout.branch === 'official' ? 'Official library' : 'Research library',
      source: 'paired-ibex', scope: 'paired-ibex', conditions: layout.candidate ? `SKY130 · Ibex · fixed candidate ${layout.candidate} · ${routingPolicyLabels[layout.routingPolicy ?? 'default']}` : 'SKY130 · Ibex · archived routing run',
      status: layout.stage === 'finish' ? 'Final chip GDS' : 'Global routing checkpoint',
      sampledLayout: layout
    })),
    ...interactions.map(interaction => ({id:`interaction:${interaction.id}`, name:interaction.title, candidate:interaction.id, source:'cell-interaction', scope:'cell-interaction', conditions:`Single inverter · 7T/9T × NFET vth0 scales 0.95/1.05 · 1.8 V · 25 °C · analytical distributed RC`, status:'Measured cell interaction · unresolved effect qualification', interaction})),
    ...diagnostics.map(diagnostic => ({ id: `diagnostic:${diagnostic.id}`, name: diagnostic.title, candidate: diagnostic.id, source: 'research-diagnostic', scope: 'research-diagnostic', conditions: 'Two fixed latch instances · six physical signal escapes · receipt SHA256: ' + diagnostic.receiptSha256, status: 'Scoped physical PASS · research only', diagnostic })),
    ...(goldenPv ? [{ id: 'golden-pv-regression', name: 'Three-golden PV checker regression', candidate: 'Official controls · separate from generated candidates', source: 'golden-pv', scope: 'golden-pv', conditions: goldenPv.receiptSha256 ? `Receipt SHA256: ${goldenPv.receiptSha256}` : 'No verified immutable receipt', status: goldenPv.available ? goldenPv.cells.every(cell => cell.status === 'PASS') ? 'Verified checker regression · PASS' : 'Verified checker regression · FAIL' : 'Unavailable', goldenPv }] : []),
    ...pairedRuns.flatMap(run => run.branches.map(branch => ({ id: `paired:${run.id}:${branch.kind}`, name: 'Paired Ibex', candidate: `${run.id} · ${branch.kind}`, source: 'paired-ibex', scope: 'paired-ibex', conditions: `Common plan SHA-256: ${run.planSha256} · candidate variables not recorded`, status: branch.status, paired: {run, branch} }))),
    ...saved.map(row => ({ id: row.id, name: row.name, candidate: row.label, source: row.origin, scope: row.mode, conditions: row.conditions, status: isSelectionResult(row) ? row.evaluation.status : 'Complete · measured', saved: row })),
    ...native.map(row => ({ id: row.id, name: row.label, candidate: row.id, source: 'cell-architecture', scope: 'native', conditions: 'Requested settings (native application unverified): ' + Object.entries(row.variables).map(([k,v]) => `${k}: ${v}`).join(' · '), status: row.status, native: row })),
    ...scans.map(row => ({ id: `scan:${row.id}`, name: 'NMOS W/L scan', candidate: row.id, source: 'scan', scope: 'scan', conditions: `${row.detail?.runs.length ?? 'Pending'} recorded runs · ${row.createdAt}`, status: row.status, scan: row })),
    ...pipelines.map(row => ({ id: `pipeline:${row.pipeline.id}`, name: row.label, candidate: row.pipeline.id, source: 'pipeline', scope: 'pipeline', conditions: 'Recorded platform child jobs', status: row.pipeline.status, pipeline: row })),
  ];
}
export function resultScope(scope: string): string { return scope === 'cell-interaction' ? 'Single-cell interaction / analytical RC' : scope === 'research-diagnostic' ? 'Research diagnostic / physical escapes' : scope === 'paired-ibex' ? 'Native paired Ibex' : scope === 'golden-pv' ? 'Checker regression / official controls' : scope === 'liberty' ? 'Pre-layout Liberty / OpenSTA' : scope === 'native' ? 'Native workflow / registry' : scope === 'scan' ? 'NMOS W/L scan' : scope === 'pipeline' ? 'Platform pipeline' : measurementMode(scope as 'schematic' | 'extracted'); }
export function resultSource(source: string): string { return ({ 'cell-interaction': 'Cell interaction', 'research-diagnostic': 'Research diagnostic', 'paired-ibex': 'Paired Ibex', 'golden-pv': 'Checker regression / official controls', optimization: 'Automatic optimization', experiment: 'Batch experiment', selection: 'Standard-cell selection', 'cell-architecture': 'Cell architecture', scan: 'NMOS W/L scan', pipeline: 'Platform pipeline' } as Record<string,string>)[source] ?? source; }
