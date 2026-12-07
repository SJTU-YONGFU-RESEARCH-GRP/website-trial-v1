import {cellMatrixAvailability} from './cellMatrixOptions';
import {DtcoInteractionGroupReadiness,interactionGroupBlocked,type InteractionGroup} from './DtcoInteractionGroupReadiness';
import {supportsExperimentalScale,experimentalCells,experimentalAccess,normalizeExperimentalCell,experimentalDraft,type ExperimentalCell} from './experimentalCellOptions';
import { useState, type FormEvent } from "react";
import type { AcgCellgenVariables, AcgCellgenVariableName, AcgExperimentalOptions } from "../../../shared/contracts/acgCellgen";
import { architectureFields, type CellArchitectureCapabilities } from "./cellArchitectureHelpers";
import { ResearchTemplateComplianceBanner } from "./ResearchTemplateComplianceBanner";

export interface DtcoCellArchitectureInputProps {
  available: boolean;
  experimental?: AcgExperimentalOptions;
  unavailableReason?: string;
  capabilities: CellArchitectureCapabilities;
  busy?: boolean;
  readOnly?: boolean;
  initialValue?: AcgCellgenVariables;
  initialCellName?:ExperimentalCell;
  loading?: boolean;
  error?: string | null;
  interactionGroups?:InteractionGroup[];
  interactionGroupsLoading?:boolean;
  matrixBusy?:boolean;
  matrixError?:string|null;
  onSubmitMatrix?(variables:AcgCellgenVariables,cellName:ExperimentalCell,groupId?:string):void;
  onSubmit?(variables: AcgCellgenVariables,cellName?:ExperimentalCell): void;
}
const defaults: AcgCellgenVariables = { cell_height_tracks: 7, pin_access_count: 1, pin_offset_phase: 0, tx_arrangement: "fold", vth0Scale: 1 };
export function DtcoCellArchitectureInput({ available, unavailableReason, capabilities, experimental, busy = false, readOnly = false, initialValue = defaults, initialCellName='sky130_inverter', loading = false, error, onSubmit, matrixBusy=false, matrixError, onSubmitMatrix, interactionGroups=[], interactionGroupsLoading=false }: DtcoCellArchitectureInputProps): JSX.Element {
  const [rawValue, setValue] = useState<AcgCellgenVariables>(initialValue);
  const [requestedGroup,setGroup]=useState<string|null>(null);
  const selectedGroup=requestedGroup??interactionGroups[0]?.id??'';
  const group=interactionGroups.find(group=>group.id===selectedGroup);
  const groupId=group?.id;
  const missingGroup=!!selectedGroup&&!groupId;
  const [requestedCell,setCell]=useState<ExperimentalCell>(initialCellName);
  const normalized=normalizeExperimentalCell(experimental,requestedCell,rawValue),value=normalized.variables,cellName=normalized.cellName;
  const cells=experimentalCells(experimental),selected=cells.find(c=>c.cellName===cellName);
  const arrangements=selected?.arrangements??[];
  const arrangementAvailable=arrangements.length>0;
  const access=experimentalAccess(experimental,cellName,value.cell_height_tracks);
  const accessAvailable=!!experimental&&access.length>1;
  const label=cellName==='sky130_inverter'?'INV':'NAND2_2';
  const switchCell=(next:ExperimentalCell)=>{const nextValue=normalizeExperimentalCell(experimental,next,value);setCell(nextValue.cellName);setValue(nextValue.variables);};
  const update = (key: AcgCellgenVariableName, next: string | number) => setValue(() => experimental?normalizeExperimentalCell(experimental,cellName,{...value,[key]:next}).variables:({...value,[key]:next}));
  const continuousScale = experimental?.continuousNfetVth0 === true;
  const valid = [7, 9].includes(value.cell_height_tracks) && [1, 2].includes(value.pin_access_count) && [0, 1].includes(value.pin_offset_phase) && ["fold", "interdigit"].includes(value.tx_arrangement) && (experimental ? supportsExperimentalScale(experimental,value.vth0Scale) : [.95,1,1.05].includes(value.vth0Scale));
  const experimentalValid = !experimental || !!experimentalDraft(experimental,cellName,value);
  const matrix=cellMatrixAvailability(experimental??null,cellName,value);
  const groupBlocked=interactionGroupBlocked(group,value);
  const disabled = busy || matrixBusy || loading || readOnly || !available || !onSubmit;
  const submit = (event: FormEvent) => { event.preventDefault(); if (!disabled && valid && experimentalValid) onSubmit?.({ ...value },cellName); };
  return <section className="jobs-card" aria-labelledby="dtco-cell-architecture-input-title">
    <div className="jobs-card__heading"><div><h2 id="dtco-cell-architecture-input-title">Cell architecture exploration</h2><p>Explore administrator-configured cells through the experimental workflow.</p></div></div>
    <ResearchTemplateComplianceBanner />
    <p>For an automatic comparison, select a configured downstream group and submit the four combinations below. The platform continues through candidate preparation, qualification checks and repeated paired runs. For an individual cell submission, select compatible completed workflows in Results to prepare a candidate library.</p>
    <p className="jobs-notice jobs-notice--warning">Cell-generation results alone do not establish Ibex PPA or library acceptance. Whole-Ibex results become available only after the downstream workflow completes its checks and runs. Only server-listed cell, height, arrangement and NMOS nominal model scaling combinations may be submitted. Pin access and phase are available only as administrator-configured joint combinations; requested settings do not establish actual application.</p>
    {experimental ? <p>Profile: {experimental.profile}. Only explicitly configured combinations are available. Catalog availability does not establish measured qualification.</p> : null}
    {loading ? <p role="status">Loading native cell architecture capabilities…</p> : null}
    {error ? <p className="jobs-notice jobs-notice--error" role="alert">{error}</p> : null}
    {!available ? <p className="jobs-notice jobs-notice--warning">Native execution unavailable: {unavailableReason ?? "No verified native runtime is configured."}</p> : null}
    {readOnly ? <p className="jobs-notice jobs-notice--warning">Submission is disabled in read-only mode.</p> : null}
    <form onSubmit={submit}><fieldset className="dtco-fieldset" disabled={disabled}><legend>Architecture vector</legend>
      <div className="dtco-grid">{experimental?<label>Cell<select aria-label="Cell" value={cellName} disabled={!cells.length} onChange={event=>switchCell(event.target.value as ExperimentalCell)}>{cells.map(c=><option key={c.cellName} value={c.cellName}>{c.cellName==='sky130_inverter'?'INV':'NAND2_2'}</option>)}</select></label>:null}{architectureFields.filter(field=>!experimental||!['pin_access_count','pin_offset_phase'].includes(field.key)).map(field => <label key={field.key}>{field.label}
        <select value={value[field.key]} disabled={field.key==="tx_arrangement"?experimental?!arrangementAvailable:!capabilities[field.key].available:!capabilities[field.key].available} onChange={event => update(field.key, field.key === "tx_arrangement" ? event.target.value : Number(event.target.value))}>
          {field.values.filter(option => (field.key !== "cell_height_tracks" || !experimental || selected?.heights.includes(option as 7 | 9)) && (field.key!=="tx_arrangement" || !experimental || (arrangements.length?arrangements.includes(option as "fold"|"interdigit"):option==="fold"))).map(option => <option key={option} value={option}>{option}</option>)}
        </select>
        <small>{(field.key==="tx_arrangement"&&experimental?arrangementAvailable:capabilities[field.key].available) ? "Supported by the configured native branch." : capabilities[field.key].reason ?? "Not implemented by the configured native branch; this value is fixed."}</small>
      </label>)}
      {experimental?<label>Pin access / phase<select aria-label="Pin access / phase" disabled={!accessAvailable} value={`${value.pin_access_count}:${value.pin_offset_phase}`} onChange={event=>{const pins=access.find(v=>`${v[0]}:${v[1]}`===event.target.value);if(pins)setValue({...value,pin_access_count:pins[0],pin_offset_phase:pins[1]});}}>{access.map(([count,phase])=><option key={`${count}:${phase}`} value={`${count}:${phase}`}>Count {count} · phase {phase}</option>)}</select><small>{accessAvailable?'Joint combinations listed by the configured native profile.':'No variable pin-access profile is configured for this cell and height; count 1 / phase 0 is fixed.'}</small></label>:null}
      <label>{experimental ? "NMOS nominal vth0 scale" : "Threshold voltage scale (vth0Scale)"}: {continuousScale ? value.vth0Scale : value.vth0Scale.toFixed(3)}
        {continuousScale ? <input aria-label="NMOS nominal vth0 scale" aria-valuetext={`${value.vth0Scale} × nominal NMOS vth0`}
          type="range" min="0.95" max="1.05" step="0.00001" value={value.vth0Scale} disabled={!capabilities.vth0Scale.available}
          onChange={event => update("vth0Scale",event.currentTarget.valueAsNumber)} /> : <input aria-label={experimental?"NMOS nominal vth0 scale":"Threshold voltage scale"} aria-valuetext={`${value.vth0Scale.toFixed(2)} × nominal NMOS vth0`} type="range" min="0" max="2" step="1" value={[.95,1,1.05].indexOf(value.vth0Scale)} disabled={!capabilities.vth0Scale.available} onChange={event=>{const scale=([.95,1,1.05] as const)[Number(event.target.value)];if(scale!==undefined&&(!experimental||experimental.nfetVth0Scales.includes(scale)))update("vth0Scale",scale);}} />}
        <small>{continuousScale ? "0.95–1.05" : "0.95 · 1.00 · 1.05"} × nominal NMOS vth0</small>
        <small>{capabilities.vth0Scale.available ? experimental ? "Single-cell research only. The PMOS model remains at its nominal value." : "0.95–1.05 × the locked threshold voltage." : capabilities.vth0Scale.reason ?? "Not implemented by the configured native branch; this value is fixed."}</small>
      </label></div>
      <button className="jobs-primary-button" type="submit" disabled={disabled || !valid || !experimentalValid}>{busy ? "Submitting…" : `Submit experimental ${label}`}</button>
      {onSubmitMatrix?<><label>2×2 downstream automation<select aria-label="2×2 downstream automation" value={selectedGroup} disabled={!interactionGroups.length} onChange={event=>setGroup(event.target.value)}><option value="">Cell workflows only — full-flow automation disabled</option>{interactionGroups.map(group=><option key={group.id} value={group.id}>{group.label}</option>)}</select><small>{interactionGroupsLoading?'Loading administrator automation groups…':interactionGroups.length?'Administrator templates continue through candidate preparation, evidence checks and paired repeats when their actual gates pass.':'Cell workflows only — full-flow configuration unavailable. Only the four cell workflows will be submitted.'}</small></label><DtcoInteractionGroupReadiness group={group} value={value}/><button className="jobs-secondary-button" type="button" disabled={disabled||!matrix.available||missingGroup||interactionGroupsLoading||groupBlocked} onClick={()=>{if(!disabled&&matrix.available&&!missingGroup&&!interactionGroupsLoading&&!groupBlocked)onSubmitMatrix({...value},cellName,groupId);}}>{matrixBusy?'Submitting 2×2 workflows…':'Submit 7T/9T × 0.95/1.05 workflows'}</button><p className="hint">The four combinations use 7T/9T and NMOS scales 0.95/1.05, retaining the selected cell, arrangement and pin access / phase. With a downstream group selected, the platform also runs the candidate and paired-comparison stages. Submission alone does not establish a measured interaction.</p>{!matrix.available?<p className="jobs-notice jobs-notice--warning">{matrix.reason}</p>:null}{missingGroup?<p className="jobs-notice jobs-notice--warning">The selected automation group is no longer available. Select an available group or explicitly choose cell workflows only.</p>:null}</>:null}
    </fieldset></form>
    {matrixError?<p className="jobs-notice jobs-notice--error" role="alert">2×2 submission: {matrixError} Retry the same settings to resume the original request.</p>:null}
  </section>;
}
