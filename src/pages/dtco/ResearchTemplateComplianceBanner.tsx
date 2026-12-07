import { cellArchitectureComplianceTitle, cellArchitectureWarning } from './cellArchitectureHelpers';

/**
 * M02 compliance notice for the ACG-SKY130 research cell-architecture template.
 * Deliberately has no dismiss/close control: the alignment limitation must stay visible.
 */
export function ResearchTemplateComplianceBanner(): JSX.Element {
  return <aside
    className="jobs-notice jobs-notice--warning jobs-notice--critical dtco-compliance-banner"
    role="note"
    aria-label="ACG-SKY130 research template compliance notice"
    data-testid="research-template-compliance-banner"
    data-dismissible="false">
    <strong>{cellArchitectureComplianceTitle}</strong>
    <p>{cellArchitectureWarning}</p>
    <p className="hint">Research only. Non-dismissible compliance notice: official sky130_fd_sc_hd alignment is not claimed for this research template, and research cells must not be mixed into the official library flow.</p>
  </aside>;
}
