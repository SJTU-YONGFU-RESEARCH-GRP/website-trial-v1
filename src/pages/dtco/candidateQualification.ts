import type {AcgCandidateQualification,AcgCandidateQualificationCheck} from '../../../shared/contracts/acgCandidates';
export const candidateQualificationCapabilities:Record<AcgCandidateQualificationCheck['capability'],string>={selectedInterface:'Selected cell interface',geometryPhysical:'Geometry and physical evidence',measuredCharacterization:'Measured characterization',sitePdn:'Placement site and power network'};
export function latestCandidateQualification(rows:AcgCandidateQualification[],candidateId:string):AcgCandidateQualification|undefined {
  if(rows.some(row=>row.candidateId!==candidateId))throw new Error('Qualification response does not match this candidate.');
  return [...rows].sort((a,b)=>b.createdAt.localeCompare(a.createdAt)||b.id.localeCompare(a.id))[0];
}
export function candidateQualificationSummary(row?:AcgCandidateQualification):string {
  if(!row)return 'Qualification checks not recorded';
  if(row.status==='queued')return 'Qualification checks queued';
  if(row.status==='checking')return 'Checking qualification evidence…';
  if(row.status==='failed')return 'Qualification check failed';
  if(row.status==='cancelled')return 'Qualification check cancelled';
  const keys=new Set(row.checks.map(check=>`${check.branch}:${check.capability}`));
  if(row.available&&keys.size===8&&row.checks.length===8&&row.checks.every(check=>check.status==='pass'&&['reference','treatment'].includes(check.branch)&&Object.hasOwn(candidateQualificationCapabilities,check.capability)))return 'Eight checks passed; production qualification pending';
  if(row.checks.some(check=>check.status==='mismatch'))return 'Evidence mismatch; qualification pending';
  if(row.checks.some(check=>check.status==='unsupported'))return 'Unsupported evidence; qualification pending';
  return 'Missing evidence; qualification pending';
}

export function candidateCheckProgress(row?: AcgCandidateQualification): string | null {
  if (row?.status !== 'checked') return null;
  const pending: string[] = [];
  for (const branch of ['reference', 'treatment'] as const) {
    for (const [key, label] of Object.entries(candidateQualificationCapabilities)) {
      const matching = row.checks.filter(check => check.branch === branch && check.capability === key);
      if (matching.length !== 1 || matching[0].status !== 'pass') {
        pending.push(`${branch === 'reference' ? 'Reference' : 'Treatment'} · ${label}`);
      }
    }
  }
  return [`${8 - pending.length}/8 checks passed`, ...pending].join(' · ');
}
