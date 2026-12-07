import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';

// SKY130HD config.mk and TT Liberty from ORFS revision 778c4e556a6f.
const sky130hdConfig = '1a36b8fbd58ee4b6b961bc14f3ca44e7b44a4ea47faf6f116f827eb5177509d5';
const sky130hdLiberty = 'ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9';

export async function referenceSiteMasters(config:AcgPairFile,liberty:AcgPairFile,masters:string[],roles:Record<string,{cell:string}[]>) {
 const bytes=await verifiedFile(config);
 if(config.sha256!==sky130hdConfig || liberty.sha256!==sky130hdLiberty)throw Error('Unknown official SKY130HD site policy or Liberty');
 const lines=bytes.toString('utf8').replace(/\\\r?\n/g,' ').split(/\r?\n/);
 const definitions=lines.filter(line=>line.startsWith('export DONT_USE_CELLS += '));
 if(definitions.length!==1)throw Error('Ambiguous SKY130HD use policy');
 const excluded=new Set(definitions[0]!.slice('export DONT_USE_CELLS += '.length).trim().split(/\s+/));
 if(Object.values(roles).flat().some(role=>excluded.has(role.cell)))throw Error('Official use policy conflicts with a required support role');
 return masters.filter(name=>!excluded.has(name));
}
