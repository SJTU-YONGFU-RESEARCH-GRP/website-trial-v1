import {readCellInteractions} from '../../api/cellArchitecture';
import type {AcgCellInteraction} from '../../../shared/contracts/acgCellInteraction';
/** Optional evidence never changes the loading/error state of unrelated Results. */
export async function readOptionalCellInteractions(signal:AbortSignal,current:()=>boolean,accept:(rows:AcgCellInteraction[])=>void):Promise<void>{
  try {const result=await readCellInteractions(signal);if(!Array.isArray(result.data.entries))throw new Error('Interaction catalog unavailable');if(!signal.aborted&&current())accept(result.data.entries);}
  catch {if(!signal.aborted&&current())accept([]);}
}
