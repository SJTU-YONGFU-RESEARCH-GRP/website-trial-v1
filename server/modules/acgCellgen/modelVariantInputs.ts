import {validNfetVth0Scale} from './contracts.ts';
import {createHash} from 'node:crypto';
import {constants} from 'node:fs';
import fs from 'node:fs/promises';
import path from 'node:path';
import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {PreparedModuleInput} from '../dtco/preparedModuleJob.ts';
import type {GenerationSource} from './generationInputs.ts';

async function read(source:GenerationSource):Promise<Buffer>{
 if(!source || !path.isAbsolute(source.path) || await fs.realpath(source.path)!==source.path || !/^[a-f0-9]{64}$/.test(source.sha256))throw new Error('Unsafe model source');
 const fd=await fs.open(source.path,constants.O_RDONLY|constants.O_NOFOLLOW);try{const before=await fd.stat();if(!before.isFile() || before.size<=0 || before.size>16*1024*1024)throw new Error('Invalid model source size');const data=await fd.readFile(),after=await fd.stat();if(before.size!==data.length || before.mtimeMs!==after.mtimeMs || before.ctimeMs!==after.ctimeMs || createHash('sha256').update(data).digest('hex')!==source.sha256)throw new Error('Model source changed');return data;}finally{await fd.close();}
}
export async function buildModelVariantInputs(identity:AcgCellgenIdentity,inventory:GenerationSource,entry:GenerationSource,writer:GenerationSource):Promise<PreparedModuleInput[]>{
 if(!validNfetVth0Scale(identity.variables.vth0Scale) || identity.sourceHashes.modelSourceInventory!==inventory.sha256 || identity.sourceHashes.modelVariantWriter!==writer.sha256)throw new Error('Unbound or unsupported diagnostic model selection');
 const raw=await read(inventory),script=await read(writer);const parsed=JSON.parse(raw.toString('utf8'));if(parsed.schemaVersion!=='dtco.model-closure.inventory.v1' || !Array.isArray(parsed.files) || !parsed.files.length || parsed.files.length>100)throw new Error('Invalid model inventory');
 const root=path.dirname(entry.path),out:PreparedModuleInput[]=[{relativePath:'model-inventory.json',role:'model-inventory',content:raw,sha256:inventory.sha256},{relativePath:'model-variant.py',role:'model-writer',content:script,sha256:writer.sha256}];const seen=new Set<string>();
 for(const item of parsed.files){if(typeof item.path!=='string' || item.path.startsWith('/') || item.path.split('/').some((x:string)=>!x || x==='.' || x==='..') || seen.has(item.path))throw new Error('Unsafe model inventory path');seen.add(item.path);const data=await read({path:path.join(root,item.path),sha256:item.sha256});out.push({relativePath:`model-source/${item.path}`,role:'model-source',content:data,sha256:item.sha256});}
 if(!seen.has(path.basename(entry.path)) || parsed.files.find((x:{path:string})=>x.path===path.basename(entry.path))?.sha256!==entry.sha256)throw new Error('Model entry does not belong to inventory');return out;
}
