import type {AcgLibraryPreparationView} from '../../../shared/contracts/acgInteractionSubmission';

const preparationLabels:Record<AcgLibraryPreparationView['status'],string>={queued:'Queued',running:'Preparing required cells',blocked:'Required cells unavailable','ready-for-assembly':'Ready for assembly',constructed:'Assembled; qualification pending',failed:'Preparation failed',cancelling:'Cancelling',cancelled:'Cancelled'};
const itemLabels:Record<AcgLibraryPreparationView['items'][number]['status'],string>={pending:'Pending',running:'Running',complete:'Cell workflow complete',unsupported:'Unsupported cell',failed:'Cell workflow failed',cancelled:'Cell workflow cancelled'};

/** Optional server-owned progress, within the existing coordinate Results. */
export function DtcoLibraryPreparationProgress({preparation,onView}:{preparation?:AcgLibraryPreparationView;onView?(ids:string[]):void}){
 if(!preparation)return null;
 return <details>
  <summary>Research library · {preparationLabels[preparation.status]}</summary>
  <p>Required cells are prepared automatically. Assembly does not grant qualification or flow eligibility.</p>
  {preparation.issue?<p className="jobs-notice jobs-notice--warning">{preparation.issue}</p>:null}
  <p>Assembly: {preparation.assembly==='constructed'?'Constructed; qualification pending':preparation.assembly==='ready'?'Ready to assemble':'Pending'}</p>
  <div className="jobs-table-scroll"><table className="jobs-table">
   <thead><tr><th>Required cell</th><th>Function</th><th>Status / reason</th><th>Result</th></tr></thead>
   <tbody>{preparation.items.map(item=><tr key={item.master}>
    <td>{item.master}</td><td>{item.function}</td>
    <td>{itemLabels[item.status]}{item.issue?<p className="jobs-notice jobs-notice--warning">{item.issue}</p>:null}</td>
    <td>{item.childWorkflowId?<button type="button" className="jobs-secondary-button" disabled={!onView} onClick={()=>onView?.([`workflow:${item.childWorkflowId}`])}>View cell workflow</button>:<span>Not available</span>}</td>
   </tr>)}</tbody>
  </table></div>
 </details>;
}
