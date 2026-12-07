import type {AcgCellgenVariables,AcgExperimentalOptions} from '../../../shared/contracts/acgCellgen';
import {experimentalDraft,type ExperimentalCell} from './experimentalCellOptions';
/** Every corner must retain the current cell/arrangement/joint pin tuple; never normalize it to fit. */
export function cellMatrixAvailability(options:AcgExperimentalOptions|null,cell:ExperimentalCell,value:AcgCellgenVariables):{available:boolean;reason:string|null}{
 if(!options?.available)return {available:false,reason:options?.reason??'No experimental catalog is configured.'};
 for(const height of [7,9] as const)for(const scale of [.95,1.05] as const){
  if(!experimentalDraft(options,cell,{...value,cell_height_tracks:height,vth0Scale:scale}))return {available:false,reason:`The current cell, arrangement and pin access / phase are not available at ${height}T × ${scale.toFixed(2)}. All four combinations are required.`};
 }
 return {available:true,reason:null};
}
