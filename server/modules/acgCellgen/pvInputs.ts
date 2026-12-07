import {createHash} from 'node:crypto';
import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {DtcoPipelineArtifactRef} from '../../../shared/contracts/dtcoPipeline.ts';
import type {PreparedModuleInput} from '../dtco/preparedModuleJob.ts';
import type {GenerationSource} from './generationInputs.ts';
import {verifiedFile} from './diagnosticConfig.ts';
import {verifyPdkInventory} from './pdkInventory.ts';
export const parallelLvsDeckSha256 = 'c872c2d0a0cdc2993be85ce71b152d05b2c37140dde9b436500e1abd23b7d7aa';
export const parallelLvsDeckPath = 'decks/sky130-reference-parallel.lvs';
export async function buildPvInputs(identity:AcgCellgenIdentity,assets:Record<string,GenerationSource>,netlist:GenerationSource,pdkRoot:string,pdkInventory:GenerationSource,gds:DtcoPipelineArtifactRef,layoutTop?:string):Promise<PreparedModuleInput[]>{
 if(identity.sourceHashes.netlist!==netlist.sha256)throw new Error('Unbound original netlist');
 if(identity.sourceHashes.pdkInventory!==pdkInventory.sha256)throw new Error('Unbound PDK inventory');await verifyPdkInventory(pdkRoot,pdkInventory);
 const inputs:PreparedModuleInput[]=[];
 if (identity.sourceHashes.pvParallelLvsDeck || assets.pvParallelLvsDeck) {
  const deck = assets.pvParallelLvsDeck;
  if (identity.sourceHashes.pvParallelLvsDeck !== parallelLvsDeckSha256 || deck?.sha256 !== parallelLvsDeckSha256 ||
      assets.pdkLvsDeck?.sha256 !== '447865a68283a0b21ed3ed48162a273f60703bb11851cc9f59e393bf0120bfa2')
   throw new Error('Unbound parallel-device LVS deck');
  inputs.push({relativePath:parallelLvsDeckPath,role:'acg-parallel-lvs-deck',content:await verifiedFile(deck),sha256:deck.sha256});
 }
 let reference=netlist;
 if(assets.pvReference || assets.pvMappingEvidence){
  const normalized=assets.pvReference, evidence=assets.pvMappingEvidence;
  if(!normalized || !evidence || identity.sourceHashes.pvReference!==normalized.sha256 || identity.sourceHashes.pvMappingEvidence!==evidence.sha256)throw new Error('Unbound PV alias evidence');
  const original=(await verifiedFile(netlist)).toString('utf8'), target=(await verifiedFile(normalized)).toString('utf8');
  const proof=JSON.parse((await verifiedFile(evidence)).toString('utf8'));
  const aliases:Record<string,string>={nmos:'sky130_fd_pr__nfet_01v8',pmos:'sky130_fd_pr__pfet_01v8_hvt'};
  if(proof.schemaVersion!=='acg.pv-reference.alias-normalization.v1' || proof.generatorInputSha256!==netlist.sha256 || proof.pvReferenceSha256!==normalized.sha256 || JSON.stringify(proof.mapping)!==JSON.stringify(aliases) || !assets.officialDerivedConversion || !assets.officialDerivedEquivalence || proof.conversionManifestSha256!==assets.officialDerivedConversion.sha256 || proof.sourceEquivalenceEvidenceSha256!==assets.officialDerivedEquivalence.sha256 || identity.sourceHashes.officialDerivedConversion!==proof.conversionManifestSha256 || identity.sourceHashes.officialDerivedEquivalence!==proof.sourceEquivalenceEvidenceSha256)throw new Error('PV alias proof differs');
  let count=0;const transformed=original.replace(/^(\s*[xX]\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+)(nmos|pmos)(?=\s)/gm,(_m,prefix:string,alias:string)=>{count++;return prefix+aliases[alias];});
  if(count===0 || transformed!==target)throw new Error('PV normalized reference changes more than declared model aliases');
  await verifiedFile(assets.officialDerivedConversion);await verifiedFile(assets.officialDerivedEquivalence);
  reference=normalized;
  inputs.push({relativePath:'source-cell.sp',role:'acg-original-netlist',content:await verifiedFile(netlist),sha256:netlist.sha256},{relativePath:'pv-mapping-evidence.json',role:'acg-pv-mapping-evidence',content:await verifiedFile(evidence),sha256:evidence.sha256});
 }

 for(const [name,key,ref] of [['pv_sky130.py','pvDriver',assets.pvDriver],['decks/check_single_top.rb','pvTopCheck',assets.pvTopCheck],['decks/sky130A-feol.lydrc','pvFeolDeck',assets.pvFeolDeck]] as const){if(!ref || identity.sourceHashes[key]!==ref.sha256)throw new Error(`Unbound PV input: ${key}`);inputs.push({relativePath:name,role:`acg-${key}`,content:await verifiedFile(ref),sha256:ref.sha256});}
 const referenceBytes=await verifiedFile(reference);const top=layoutTop ?? identity.cellName;const renamed=renamePvTop(referenceBytes.toString('utf8'),identity.cellName,top);
 inputs.push({relativePath:'normalized-cell.sp',role:'acg-normalized-reference',content:referenceBytes,sha256:reference.sha256},{relativePath:'cell.sp',role:'acg-layout-reference',content:renamed,sha256:createHash('sha256').update(renamed).digest('hex')});
 inputs.push({relativePath:'cell.gds',role:'generation-gds',artifact:gds});return inputs;
}

/** Rename only a single flat reference declaration, preserving its ports and all devices. */
export function renamePvTop(reference:string,logical:string,layout:string):string{
 if(!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(logical) || !/^[A-Za-z_][A-Za-z0-9_$]*$/.test(layout))throw new Error('Invalid PV top');
 const lines=reference.split('\n');const starts=lines.map((line,i)=>/^\s*\.subckt\s+(\S+)/i.exec(line)?i:-1).filter(i=>i>=0);const ends=lines.map((line,i)=>/^\s*\.ends(?:\s|$)/i.test(line)?i:-1).filter(i=>i>=0);
 if(starts.length!==1 || ends.length!==1 || ends[0]<=starts[0])throw new Error('PV reference must have exactly one flat subcircuit');
 const start=/^(\s*\.subckt\s+)(\S+)(\s+.*)$/i.exec(lines[starts[0]]),end=/^(\s*\.ends)(?:\s+(\S+))?(\s*)$/i.exec(lines[ends[0]]);
 if(!start || !end || start[2]!==logical || (end[2]!==undefined && end[2]!==logical))throw new Error('PV logical subcircuit mismatch');
 lines[starts[0]]=start[1]+layout+start[3];lines[ends[0]]=end[1]+' '+layout+end[3];return lines.join('\n');
}
