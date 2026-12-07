import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import {verifiedFile} from './diagnosticConfig.ts';
import type {GenerationSource} from './generationInputs.ts';
/** Verify every path and every byte of the transitive KLayout PDK tree. */
export async function verifyPdkInventory(root:string,inventory:GenerationSource):Promise<void>{
 if(!path.isAbsolute(root) || await fs.realpath(root)!==root)throw new Error('Invalid PDK root');
 const json=JSON.parse((await verifiedFile(inventory)).toString('utf8'));if(json.schemaVersion!=='acg.pdk.inventory.v1' || !json.files || typeof json.files!=='object' || Array.isArray(json.files))throw new Error('Invalid PDK inventory');
 const entries=Object.entries(json.files) as [string,string][];if(!entries.length || entries.length>1000)throw new Error('Invalid PDK inventory size');
 const base=path.join(root,'libs.tech/klayout');if(await fs.realpath(base)!==base)throw new Error('Unsafe PDK tree');
 const actual:string[]=[];const visit=async(dir:string,prefix:string):Promise<void>=>{for(const entry of await fs.readdir(dir,{withFileTypes:true})){const relative=prefix?`${prefix}/${entry.name}`:entry.name;if(entry.isSymbolicLink())throw new Error('Symlink in PDK');if(entry.isDirectory())await visit(path.join(dir,entry.name),relative);else if(entry.isFile())actual.push(relative);else throw new Error('Unexpected PDK entry');}};await visit(base,'');
 if(actual.length!==entries.length || actual.some(x=>!Object.hasOwn(json.files,x)))throw new Error('PDK inventory set differs');
 for(const [name,digest] of entries){if(name.startsWith('/') || name.split('/').some(x=>!x || x==='.' || x==='..') || !/^[a-f0-9]{64}$/.test(digest))throw new Error('Unsafe PDK inventory entry');const file=path.join(base,name);if(await fs.realpath(file)!==file || createHash('sha256').update(await fs.readFile(file)).digest('hex')!==digest)throw new Error('PDK file differs: '+name);}
}
