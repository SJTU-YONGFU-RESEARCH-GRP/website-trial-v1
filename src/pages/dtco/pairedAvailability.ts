/** Presentation only. Server admission and its original reasons remain authoritative. */
const existing:Record<string,string>={
 'Candidate-bound abutment and pin-access qualification is unavailable':'Placement and pin access have not been verified for this library.',
 'Qualified support and sequential master closure is unavailable':'The required support cells and sequential cells are not yet qualified.',
 'Research library membership in the common frozen GDS is not verified':'The shared layout file has not been verified to contain this research library.',
 'Paired native runtime and admission fence are unavailable':'The paired execution environment is not yet verified.',
 'No administrator-pinned paired runtime and candidate library plan is configured.':'An administrator must configure the two libraries and comparison inputs.',
 'Paired administrator configuration is incomplete.':'An administrator must finish configuring the comparison.',
 'Paired artifact storage is unavailable.':'Result storage is unavailable. Ask an administrator to check the service.',
 'The configured paired worker tool has not passed its health check.':'The execution tool is not ready. Ask an administrator to check the service.',
 'The administrator-pinned paired plan or runtime could not be verified. Ask an administrator to inspect its immutable closure.':'The configured libraries or comparison inputs could not be verified. Ask an administrator to review the setup.',
};
const capabilities:Record<string,string>={selectedInterface:'required cells, ports and support cells',geometryPhysical:'cell geometry, placement and pin access',measuredCharacterization:'measured timing and power',sitePdn:'placement rows and power connections'};
export function pairedAvailabilityReason(reason:string):string{
 const match=/^(reference|treatment)\/(selectedInterface|geometryPhysical|measuredCharacterization|sitePdn): (missing|unsupported|mismatch)(?: — .*|)$/.exec(reason);
 if(match){const library=match[1]==='reference'?'Reference library':'Research library',subject=capabilities[match[2]];
  if(match[3]==='missing')return `${library}: evidence for ${subject} is missing.`;
  if(match[3]==='unsupported')return `${library}: verification of ${subject} is not yet available.`;
  return `${library}: evidence for ${subject} does not match the selected library or comparison settings.`;
 }
 return existing[reason]??(/(?:\/|sha256|schema|parser|closure|fence|pinned|context)/i.test(reason)?'A comparison requirement could not be verified. Ask an administrator to review the technical details.':reason);
}
