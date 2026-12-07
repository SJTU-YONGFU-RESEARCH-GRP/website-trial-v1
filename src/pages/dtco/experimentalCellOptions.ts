import { validNfetVth0Scale } from '../../../shared/contracts/acgCellgen';
import type {AcgExperimentalOptions,AcgExperimentalSubmission,AcgCellgenVariables} from '../../../shared/contracts/acgCellgen';
export type ExperimentalCell=NonNullable<AcgExperimentalSubmission['cellName']>;
export function supportsExperimentalScale(options: AcgExperimentalOptions | undefined, scale: number): boolean {
 return options?.continuousNfetVth0 === true ? validNfetVth0Scale(scale) : !!options?.nfetVth0Scales.some(preset => preset === scale);
}
export function experimentalCells(options?:AcgExperimentalOptions):NonNullable<AcgExperimentalOptions['capabilities']>{
 return options?.capabilities??(options?[{cellName:'sky130_inverter' as const,heights:options.heights,arrangements:[]}]:[]);
}
/** Values are joint profile-backed tuples, never independent count/phase ranges. */
export function experimentalAccess(options:AcgExperimentalOptions|undefined,cell:ExperimentalCell,height:7|9):Array<[1|2,0|1]> {
 const values=experimentalCells(options).find(c=>c.cellName===cell)?.accessCombinations?.find(c=>c.height===height)?.values;
 return values?.length?values:[[1,0]];
}
function validAccess(c:NonNullable<AcgExperimentalOptions['capabilities']>[number]){
 return c.accessCombinations===undefined||Array.isArray(c.accessCombinations)&&new Set(c.accessCombinations.map(a=>a.height)).size===c.accessCombinations.length&&c.accessCombinations.every(a=>c.heights.includes(a.height)&&Array.isArray(a.values)&&new Set(a.values.map(v=>JSON.stringify(v))).size===a.values.length&&a.values.every(v=>Array.isArray(v)&&v.length===2&&[1,2].includes(v[0])&&[0,1].includes(v[1])));
}
export function validExperimentalOptions(x:AcgExperimentalOptions):boolean {
 return !!x&&(x.catalogSha256===undefined||typeof x.catalogSha256==='string'&&/^[a-f0-9]{64}$/.test(x.catalogSha256))&&typeof x.available==='boolean'&&(x.continuousNfetVth0===undefined||typeof x.continuousNfetVth0==='boolean')&&x.profile==='sky130-legacy'&&x.cellName==='sky130_inverter'&&Array.isArray(x.heights)&&x.heights.every(n=>[7,9].includes(n))&&Array.isArray(x.nfetVth0Scales)&&x.nfetVth0Scales.every(n=>[.95,1,1.05].includes(n))&&(!x.capabilities||Array.isArray(x.capabilities)&&new Set(x.capabilities.map(c=>c.cellName)).size===x.capabilities.length&&x.capabilities.every(c=>['sky130_inverter','sky130_fd_sc_hd__nand2_2'].includes(c.cellName)&&Array.isArray(c.heights)&&c.heights.length>0&&c.heights.every(h=>c.cellName==='sky130_inverter'?[7,9].includes(h):h===9)&&validAccess(c)&&Array.isArray(c.arrangements)&&(c.cellName==='sky130_inverter'?c.arrangements.length===0:c.arrangements.length>0&&c.arrangements.every(a=>['fold','interdigit'].includes(a)))))&&(!x.available||x.nfetVth0Scales.length>0&&experimentalCells(x).length>0);
}
export function normalizeExperimentalCell(options:AcgExperimentalOptions|undefined,cell:ExperimentalCell,value:AcgCellgenVariables){
 const cells=experimentalCells(options),selected=cells.find(c=>c.cellName===cell)??cells[0];
 if(!selected)return {cellName:cell,variables:value};
 const height=selected.heights.includes(value.cell_height_tracks)?value.cell_height_tracks:selected.heights[0]!;
 const allowed=experimentalAccess(options,selected.cellName,height),pins=allowed.find(v=>v[0]===value.pin_access_count&&v[1]===value.pin_offset_phase)??allowed[0]!;
 return {cellName:selected.cellName,variables:{...value,pin_access_count:pins[0],pin_offset_phase:pins[1],cell_height_tracks:height,tx_arrangement:selected.arrangements.includes(value.tx_arrangement)?value.tx_arrangement:selected.arrangements[0]??'fold',vth0Scale:supportsExperimentalScale(options,value.vth0Scale)?value.vth0Scale:options?.nfetVth0Scales[0]??1}};
}
export function experimentalDraft(options:AcgExperimentalOptions|null,cell:ExperimentalCell,value:AcgCellgenVariables):Omit<AcgExperimentalSubmission,'idempotencyKey'>|null {
 const selected=experimentalCells(options??undefined).find(c=>c.cellName===cell);
 if(!options?.available||!selected||!selected.heights.includes(value.cell_height_tracks)||!supportsExperimentalScale(options,value.vth0Scale)||!experimentalAccess(options,cell,value.cell_height_tracks).some(v=>v[0]===value.pin_access_count&&v[1]===value.pin_offset_phase)||!(selected.arrangements.length?selected.arrangements.includes(value.tx_arrangement):value.tx_arrangement==='fold'))return null;
 return {cellHeightTracks:value.cell_height_tracks,nfetVth0Scale:value.vth0Scale,...(cell==='sky130_inverter'&&value.pin_access_count===1&&value.pin_offset_phase===0?{}:{cellName:cell,txArrangement:value.tx_arrangement}),...(value.pin_access_count===1&&value.pin_offset_phase===0?{}:{pinAccessCount:value.pin_access_count,pinOffsetPhase:value.pin_offset_phase})};
}
