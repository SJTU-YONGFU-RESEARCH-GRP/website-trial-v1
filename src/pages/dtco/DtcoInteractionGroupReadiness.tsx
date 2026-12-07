import type {AcgCandidateOptions} from '../../../shared/contracts/acgCandidates';
import type {AcgCellgenVariables} from '../../../shared/contracts/acgCellgen';
export type InteractionGroup=NonNullable<AcgCandidateOptions['interactionGroups']>[number];
const defaultControls=(value:AcgCellgenVariables)=>value.tx_arrangement==='fold'&&value.pin_access_count===1&&value.pin_offset_phase===0;
export const interactionGroupBlocked=(group:InteractionGroup|undefined,value:AcgCellgenVariables)=>group?.readiness?.ready===false&&defaultControls(value);
const coordinates:Record<string,string>={'h7-v095':'7T × 0.95','h7-v105':'7T × 1.05','h9-v095':'9T × 0.95','h9-v105':'9T × 1.05'};

/** Configuration-only default-control check; never a native qualification claim. */
export function DtcoInteractionGroupReadiness({group,value}:{group?:InteractionGroup;value:AcgCellgenVariables}){
 if(!group)return null;
 if(!group.readiness)return <p className="hint">Configuration readiness is unknown for this group; the server checks the selected settings on submit.</p>;
 return <div aria-label="Downstream group configuration readiness">
  <p className={group.readiness.ready?'hint':'jobs-notice jobs-notice--warning'}>Default-control configuration check (fold, pin count 1 / phase 0): {group.readiness.ready?'schedulable':'not schedulable'}. This is not measured qualification or flow admission.</p>
  {!defaultControls(value)?<p className="hint">The selected controls differ from this check. Readiness for the selected settings is unknown; the server will check them on submit.</p>:null}
  {group.readiness.issues.length?<ul>{group.readiness.issues.map((issue,index)=><li key={`${issue.coordinate}:${issue.master}:${issue.code}:${index}`}>{coordinates[issue.coordinate]??issue.coordinate} · {issue.master}: {issue.message}</li>)}</ul>:null}
 </div>;
}
