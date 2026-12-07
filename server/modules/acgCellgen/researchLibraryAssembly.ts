import {createHash,randomUUID} from 'node:crypto';
import * as fs from 'node:fs/promises';
import path from 'node:path';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import {assembleCandidate,candidateBaselineMasters,candidateLibertyProjection,type AssemblyRef} from './candidateAssembly.ts';
import {assembleCandidateGds} from './candidateGdsAssembly.ts';
import {resolveCandidateWorkflowInputs,type ResearchWorkflowInputs} from './candidateWorkflowInputs.ts';
import {auditResearchDffTiming} from './cellClassSemantics.ts';
const sha=(b:Buffer|string)=>createHash('sha256').update(b).digest('hex');
const check=(ok:unknown,message:string):void=>{if(!ok)throw Error(message);};

type LibertyDecl={key:string;text:string};
/**
 * Split a Liberty library body into its top-level declarations. A candidate bundle assembled by the
 * platform may contain cells whose tables reference LUT/power templates that only appear in another
 * candidate's Liberty context (for example LibCharX cells referencing `scan_nldm`/`scan_power` while a
 * latch bootstrap declares `timing_grid`/`constraint_grid`). The merged library must define every
 * template referenced by every inserted cell block, otherwise the result is not a parseable Liberty
 * library even though each candidate individually was valid.
 */
function libertyDeclarations(text:string,start:number,end:number):LibertyDecl[]{
 const items:LibertyDecl[]=[];let i=start;
 const skipTrivia=()=>{
  for(;;){
   while(i<end && /\s/.test(text[i]!))i++;
   if(text.startsWith('//',i)){while(i<end && text[i]!=='\n')i++;continue;}
   if(text.startsWith('/*',i)){const close=text.indexOf('*/',i);i=close<0?end:close+2;continue;}
   break;
  }
 };
 while(i<end){
  skipTrivia();
  if(i>=end||text[i]==='}')break;
  let j=i,inString=false;
  while(j<end){
   const ch=text[j]!;
   if(ch==='"'&&text[j-1]!=='\\')inString=!inString;
   else if(!inString&&(ch==='{'||ch===';'))break;
   j++;
  }
  if(j>=end)break;
  const key=text.slice(i,j).replace(/\s+/g,' ').trim();
  if(text[j]===';'){items.push({key,text:text.slice(i,j+1)});i=j+1;continue;}
  let depth=1;inString=false;j++;
  while(j<end&&depth>0){
   const ch=text[j]!;
   if(ch==='"'&&text[j-1]!=='\\')inString=!inString;
   else if(!inString){if(ch==='{')depth++;else if(ch==='}')depth--;}
   j++;
  }
  items.push({key,text:text.slice(i,j)});i=j;
 }
 return items;
}
/** Differing default LUT indices are harmless only when every affected table
 * explicitly retains the original axis. Other template differences stay fatal. */
function canShareGridDefaults(source:LibertyDecl, common:LibertyDecl, cell:LibertyDecl){
 const template=/^(?:lu_table_template|power_lut_template)\s*\(\s*([A-Za-z_][A-Za-z_0-9]*)\s*\)$/.exec(source.key);
 if(!template)return false;
 const axis=/\b(index_[12])\s*\(\s*"([0-9eE+.,\s-]+)"\s*\)\s*;/g;
 const declarations=(s:string)=>[...s.matchAll(axis)].map(m=>[m[1]!,m[2]!] as const);
 const original=declarations(source.text), other=new Map(declarations(common.text));
 if(source.text.replace(axis,'').replace(/\s+/g,'')!==common.text.replace(axis,'').replace(/\s+/g,''))return false;
 if(new Set(original.map(([key])=>key)).size!==original.length || other.size!==declarations(common.text).length ||
    other.size!==original.length || original.some(([key])=>!other.has(key)))return false;
 const changed=original.filter(([key,value])=>value!==other.get(key));
 if(!changed.length)return false;
 const tableName=template[1]!;
 const text=cell.text.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g,'');
 const mentions=[...text.matchAll(new RegExp('\\b'+tableName+'\\b','g'))];
 const uses=[...text.matchAll(new RegExp('\\(\\s*'+tableName+'\\s*\\)\\s*\\{([^{}]*)\\}','g'))];
 return uses.length===mentions.length && uses.every(use=>{
  const decls=libertyDeclarations(use[1]!,0,use[1]!.length);
  return changed.every(([key,value])=>{
   const local=decls.filter(decl=>decl.key.split(/[(\s]/)[0]===key);
   return local.length===1 && declarations(local[0]!.text)[0]?.[1]===value;
  });
 });
}
/** Build a synthetic baseline Liberty whose non-cell context is the union of every candidate context. */
export async function unionBaselineLiberty(cells:{masterName:string;liberty:AssemblyRef}[],first:{masterName:string;liberty:AssemblyRef}){
 const parsed:{master:string;open:string;decls:LibertyDecl[];cell:LibertyDecl}[]=[];
 for(const cell of cells){
  const bytes=await fs.readFile(cell.liberty.path);
  check(sha(bytes)===cell.liberty.sha256,'candidate liberty changed during context union');
  const text=bytes.toString('utf8');
  const libraryOpen=text.indexOf('{');
  check(libraryOpen>=0,'candidate liberty lacks a library body');
  const close=text.lastIndexOf('}');
  check(close>libraryOpen,'candidate liberty lacks a closing brace');
  const decls=libertyDeclarations(text,libraryOpen+1,close);
  const cellDecls=decls.filter((decl)=>!/^cell\s*\(/.test(decl.key));
  const cellBlocks=decls.filter((decl)=>/^cell\s*\(/.test(decl.key));
  check(cellBlocks.length===1,'candidate liberty must declare exactly one cell');
  parsed.push({master:cell.masterName,open:text.slice(0,libraryOpen+1),decls:cellDecls,cell:cellBlocks[0]!});
 }
 const wanted=parsed.find((entry)=>entry.master===first.masterName);
 if(!wanted)throw Error('bootstrap candidate missing from context union');
 const contexts=new Map<string,LibertyDecl>();
 const adjusted=new Map<string,Buffer>();
 const canonical=(text:string)=>text.replace(/\s+/g,'').replace(/"/g,'');
 // Prefer the most frequently published default to minimize derived input views.
 const counts=new Map<string,number>();
 for(const entry of parsed)for(const decl of entry.decls){
  const key=canonical(decl.text);
  counts.set(key,(counts.get(key)??0)+1);
 }
 const declarationKey=(decl:LibertyDecl)=>decl.key.includes('(')
   ? decl.key.replace(/\s*([(),:])\s*/g,'$1').replace(/\s+/g,' ')
   : decl.key.split(/[\s:]/)[0]!;
 for(const entry of parsed)for(const decl of entry.decls){
  const key=declarationKey(decl), existing=contexts.get(key);
  if(!existing || counts.get(canonical(decl.text))! > counts.get(canonical(existing.text))!)contexts.set(key,decl);
 }
 for(const entry of parsed){
  let changed=false;
  const headers=entry.decls.map(decl=>{
   const key=declarationKey(decl), common=contexts.get(key)!;
   if(canonical(common.text)===canonical(decl.text))return decl.text;
   check(canShareGridDefaults(decl,common,entry.cell),`Liberty context declaration conflict: ${key}`);
   const templateName=decl.key.match(/\(([^()]*)\)/)![1]!.trim();
   check(!entry.decls.some(other=>other!==decl && new RegExp('\\b'+templateName+'\\b').test(other.text)),
         'Shared load default referenced outside cell');
   changed=true;
   return common.text;
  });
  if(changed)adjusted.set(entry.master,Buffer.from([entry.open,...headers,entry.cell.text,'}'].join('\n')+'\n'));
 }
 const contextText=[...contexts.values()].map((decl)=>decl.text).join('\n');
 const synthetic=`${wanted.open}\n${contextText}\n${wanted.cell.text}\n}\n`;
 const bytes=Buffer.from(synthetic,'utf8');
 return {bytes,sha256:sha(bytes),adjusted};
}
export interface ResearchLibraryAssemblyOptions {
 requiredMasters:string[]; expectedSite:string; outputParent:string; outputName:string;
 gds:{python:AssemblyRef;sources:AssemblyRef[];timeoutMs:number}; ownsFence?:()=>boolean;
}
/** Server-only entrypoint: resolve completed, owned workflows before assembly. */
export async function assembleOwnedResearchLibrary(repos:Repositories,storage:StorageService,input:ResearchLibraryAssemblyOptions&{
 ownerId:string;workflowIds:string[];nativeProfiles?:Record<string,AssemblyRef>;
},signal?:AbortSignal){
 const selection=await resolveCandidateWorkflowInputs(repos,storage,input.ownerId,input.workflowIds,input.nativeProfiles,'research-library');
 return assembleResearchLibrary({...input,selection},signal);
}
/** Reuses an already server-resolved snapshot; never accept this object from HTTP. */
export async function assembleResearchLibrary(input:ResearchLibraryAssemblyOptions&{selection:ResearchWorkflowInputs},signal?:AbortSignal){
 const active=()=>{check(!signal?.aborted,'research library cancelled');check(!input.ownsFence||input.ownsFence(),'research library worker fence lost');};
 active();
 check(/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(input.outputName)&&!['.','..'].includes(input.outputName),'invalid output name');
 const parent=await fs.realpath(input.outputParent),stat=await fs.stat(parent);
 check(parent===path.resolve(input.outputParent)&&stat.isDirectory()&&(stat.mode&0o077)===0,'output parent must be canonical and private');
 const s=input.selection;
 check(s.schemaVersion==='acg.candidate-workflow-inputs.v1'&&s.ownerId.length>0&&s.cells.length>0,'verified workflow selection required');
 const cells=[...s.cells].sort((a,b)=>a.masterName.localeCompare(b.masterName,'en'));
 const names=cells.map(c=>c.masterName),required=[...input.requiredMasters].sort();
 check(required.length>0&&new Set(required).size===required.length&&new Set(names).size===names.length,'duplicate or empty required masters');
 check(JSON.stringify([...names].sort())===JSON.stringify(required),'exact research master coverage required');
 check(new Set(cells.map(c=>c.workflowId)).size===cells.length,'duplicate workflow');
 for(const cell of cells){
  check(cell.identity.profile===s.profile,'mixed research profiles');
  const masters=await candidateBaselineMasters(cell,input.expectedSite);
  check(masters.length===1&&masters[0]===cell.masterName,'generated workflow must contain exactly its own master');
 }
 active();
 // The bootstrap must carry every non-cell declaration the other cells reference (for example LibCharX
 // threshold/LUT templates). Pick the cell with the largest declared Liberty context instead of relying on
 // alphabetical order; the remaining cells are appended and only need to be a context subset.
 let first=cells[0]!, firstContext=0;
 for(const cell of cells){
  const projection=await candidateLibertyProjection(cell.liberty);
  const size=Array.isArray(JSON.parse(projection.context))?JSON.parse(projection.context).length:0;
  if(size>firstContext){first=cell;firstContext=size;}
 }
 // Both pseudo-branches contain generated sources only; no official baseline enters this bundle.
 // Replace-self handles the singleton bootstrap without weakening either existing assembler.
 const operations=Object.fromEntries(cells.map((c)=>[c.masterName,c.masterName===first.masterName?'replace' as const:'add' as const]));
 const gds=await assembleCandidateGds({...input.gds,baselineGds:[first.gds],candidates:cells.map(c=>({master:c.masterName,gds:c.gds})),
  replacementPolicy:{referenceGds:[first.gds],treatmentBaselineGds:[first.gds],referenceRequiredMasters:[first.masterName],operations},
  requiredMasters:required,outputParent:parent,outputName:input.outputName+'-gds',ownsFence:input.ownsFence},signal);
 active();
 // The merged library must define every non-cell declaration referenced by every inserted cell
 // block; build a union-context baseline instead of inheriting a single candidate's header.
 const union=await unionBaselineLiberty(cells,first);
 const assemblyRefs=new Map<string,AssemblyRef>();
 for(const [master,bytes] of union.adjusted){
  const hash=sha(bytes),file=path.join(parent,'.load-grid-'+hash+'.lib');
  try{await fs.writeFile(file,bytes,{flag:'wx',mode:0o400});}catch(e:any){if(e.code!=='EEXIST')throw e;}
  check(sha(await fs.readFile(file))===hash,'Derived load-grid view changed');
  assemblyRefs.set(master,{path:file,sha256:hash});
 }
 const unionPath=path.join(parent,'.'+input.outputName+'.union.lib');
 await fs.rm(unionPath,{force:true}).catch(()=>{});
 const unionFile=await fs.open(unionPath,'wx',0o400);
 try{await unionFile.writeFile(union.bytes);await unionFile.sync();}finally{await unionFile.close();}
 try{
 const library=await assembleCandidate({baseline:{profile:s.profile,liberty:{path:unionPath,sha256:union.sha256},lef:first.lef},
  candidates:cells.map((c)=>({profile:s.profile,master:c.masterName,operation:c.masterName===first.masterName?'replace':'add',liberty:assemblyRefs.get(c.masterName)??c.liberty,lef:c.lef})),
  requiredMasters:required,expectedSite:input.expectedSite,commonGds:gds.commonGds,outputParent:parent,outputName:input.outputName+'-library',
  ownsFence:()=>!signal?.aborted&&(!input.ownsFence||input.ownsFence())});
 active();
 const libraryManifest={path:path.join(library.directory,'manifest.json'),sha256:sha(await fs.readFile(path.join(library.directory,'manifest.json')))};
 const merged=await candidateLibertyProjection(library.liberty);
 const dffTimingIssues=Object.entries(merged.cells).flatMap(([name,block])=>auditResearchDffTiming(name,block));
 const value={dffTimingIssues,schemaVersion:'acg.research-library-assembly.v1',status:'constructed',eligible:false,qualification:'NOT_EVALUATED',
  selection:s,bootstrapWorkflowId:first.workflowId,requiredMasters:required,expectedSite:input.expectedSite,
  outputs:{liberty:library.liberty,lef:library.lef,masterList:library.masterList,commonGds:gds.commonGds},
  libraryManifest,gdsManifest:gds.manifest,gdsEvidence:gds.evidence,
  limitations:['Generated research sources only; no official treatment inheritance.',...(assemblyRefs.size?['Different default load axes accepted only for locally indexed cell tables.']:['Exact global library context required; no header normalization.']),'Construction does not establish physical or measured qualification.']};
 const bytes=Buffer.from(JSON.stringify(value,null,2)+'\n'),dest=path.join(parent,input.outputName+'.research-library.json');
 let publishedBytes=bytes;
 const temp=path.join(parent,'.'+input.outputName+'.'+randomUUID()+'.json');
 try{
  const file=await fs.open(temp,'wx',0o400);try{await file.writeFile(bytes);await file.sync();}finally{await file.close();}
  active();
  try{await fs.link(temp,dest);}catch(e:any){if(e.code!=='EEXIST')throw e;const existing=await fs.readFile(dest);
   if(!existing.equals(bytes)){
    // An unchanged pre-audit assembly may already be published under this immutable name.
    const {dffTimingIssues: ignored,...legacy}=value;
    check(existing.equals(Buffer.from(JSON.stringify(legacy,null,2)+'\n')),'research library publication conflict');
    publishedBytes=existing;
   }}
  const dir=await fs.open(parent,'r');try{await dir.sync();}finally{await dir.close();}
  check((await fs.readFile(dest)).equals(publishedBytes),'research library manifest changed');active();
  return {directory:library.directory,manifest:{path:dest,sha256:sha(publishedBytes)},...value.outputs,dffTimingIssues,status:'constructed' as const,eligible:false as const};
 }finally{await fs.unlink(temp).catch(()=>{});}
 }finally{await fs.unlink(unionPath).catch(()=>{});}
}
