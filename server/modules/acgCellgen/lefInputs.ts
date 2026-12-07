import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {DtcoPipelineArtifactRef} from '../../../shared/contracts/dtcoPipeline.ts';
import type {PreparedModuleInput} from '../dtco/preparedModuleJob.ts';
import type {GenerationSource} from './generationInputs.ts';
import {verifiedFile} from './diagnosticConfig.ts';

/** Inputs and SITE must be an explicit frozen admin profile, not inferred from candidate results. */
export async function buildLefInputs(identity:AcgCellgenIdentity,assets:Record<string,GenerationSource>,netlist:GenerationSource,gds:DtcoPipelineArtifactRef,manifest:DtcoPipelineArtifactRef):Promise<PreparedModuleInput[]> {
 const sources=[['lef-writer.py','lefWriter',assets.lefWriter],['lef-layer-map.json','lefLayerMap',assets.lefLayerMap],['lef-profile.json','lefProfile',assets.lefProfile],['cell.sp','netlist',netlist]] as const;
 const inputs:PreparedModuleInput[]=[];let profile:Record<string,unknown>|null=null;
 for(const [filename,key,source] of sources){if(!source || identity.sourceHashes[key]!==source.sha256)throw new Error(`Missing or unbound LEF ${key}`);const content=await verifiedFile(source);inputs.push({relativePath:filename,role:`acg-${key}`,content,sha256:source.sha256});if(key==='lefProfile')profile=JSON.parse(content.toString('utf8'));}
 if(!profile || profile.schemaVersion!=='acg.lef.diagnostic-profile.v1' || profile.subckt!==identity.cellName || !profile.pins || typeof profile.pins!=='object' || Array.isArray(profile.pins) || Object.entries(profile.pins).some(([k,v])=>!/^[A-Za-z_][A-Za-z0-9_$]*$/.test(k) || !['INPUT','OUTPUT','INOUT','POWER','GROUND'].includes(String(v))) || !['siteWidthNm','siteHeightNm','rowCount'].every(k=>Number.isSafeInteger(profile![k]) && Number(profile![k])>0) || typeof profile.scope!=='string' || !profile.scope.includes('provisional'))throw new Error('Invalid provisional research LEF profile');
 const composite=assets.lefCompositeBoundary && identity.sourceHashes.lefCompositeBoundary===assets.lefCompositeBoundary.sha256?assets.lefCompositeBoundary:undefined;
 if(composite)inputs.push({relativePath:'composite-boundary.json',role:'acg-lefCompositeBoundary',content:await verifiedFile(composite),sha256:composite.sha256});
 const windows=profile.pinWindows;
 if(windows!==undefined){
   if(!windows || typeof windows!=='object' || Array.isArray(windows))throw new Error('Invalid LEF pin windows');
   const spec=windows as Record<string,unknown>;
   if(spec.schemaVersion!=='acg.lef.pin-windows.v1' || spec.gdsSha256!==gds.sha256 || spec.manifestSha256!==manifest.sha256)
     throw new Error('LEF pin windows differ from generated artifacts');
   inputs.push({relativePath:'pin-windows.json',role:'acg-lefPinWindows',content:JSON.stringify(spec)});
 }
 const request={gds:'/work/input/cell.gds',manifest:'/work/input/generation.json',netlist:'/work/input/cell.sp',subckt:profile.subckt,layerMap:'/work/input/lef-layer-map.json',lef:'/work/output/lef/cell.lef',evidence:'/work/output/lef/evidence.json',siteWidthNm:profile.siteWidthNm,siteHeightNm:profile.siteHeightNm,rowCount:profile.rowCount,pins:profile.pins,...(windows?{pinWindows:'/work/input/pin-windows.json'}:{}),...(composite?{compositeBoundary:'/work/input/composite-boundary.json'}:{})};
 inputs.push({relativePath:'cell.gds',role:'generation-gds',artifact:gds},{relativePath:'generation.json',role:'generation-manifest',artifact:manifest},{relativePath:'lef-request.json',role:'lef-request',content:JSON.stringify(request)});return inputs;
}
