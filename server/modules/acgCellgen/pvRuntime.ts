import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import path from 'node:path';
import type {ModuleAdapterV1} from '../../../shared/contracts/v1.ts';
import type {AcgCellgenIdentity} from '../../../shared/contracts/acgCellgen.ts';
import type {Repositories} from '../../app/db/repositories.ts';
import type {StorageService} from '../../app/storage/storage.ts';
import type {CoreStepExecutionContextV1} from '../../app/process/coreContext.ts';
import type {GenerationSource} from './generationInputs.ts';
import {AcgBridgeOutcomeService} from './bridgeOutcome.ts';
import {buildAcgNativePlan,type AcgNativeBindings} from './nativePlan.ts';
import {executeAcgNativeStep} from './nativeExecution.ts';
import {validateIdentity} from './contracts.ts';
import {verifyCharPvSummary} from './charInputs.ts';
import {parallelLvsDeckPath,parallelLvsDeckSha256,renamePvTop} from './pvInputs.ts';
import {verifyPdkInventory} from './pdkInventory.ts';
const hash=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
export function createAcgPvRuntime(bindings:AcgNativeBindings & {schematicSubckt?:string},inventory:GenerationSource,repos:Repositories,storage:StorageService,outcomes:AcgBridgeOutcomeService, authorize:(ownerId:string,jobId:string)=>boolean=(ownerId)=>repos.users.get(ownerId)?.role==='admin'):ModuleAdapterV1{
 const verify=async()=>{if(!bindings.pdkRoot)throw new Error('Missing PDK');await verifyPdkInventory(bindings.pdkRoot,inventory);};
 const validate:ModuleAdapterV1['validateDraft']=async context=>{try{validateIdentity(context.job.parameters.acgCellgenIdentity);const id=context.job.parameters.acgCellgenIdentity;
  if(context.job.parameters.acgDiagnostic!==true || !authorize(context.job.ownerId,context.job.id) || id.sourceHashes.pdkInventory!==inventory.sha256)throw new Error('Bound authorized research diagnostic required');
  for(const [file,key] of [['pv_sky130.py','pvDriver'],['decks/check_single_top.rb','pvTopCheck'],['decks/sky130A-feol.lydrc','pvFeolDeck'],['normalized-cell.sp',context.job.parameters.acgCellgenIdentity.sourceHashes.pvReference?'pvReference':'netlist']] as const)if(context.files.find(f=>f.relativePath===file)?.sha256!==id.sourceHashes[key])throw new Error('Unbound PV source: '+key);
  if(id.sourceHashes.pvParallelLvsDeck && (id.sourceHashes.pvParallelLvsDeck!==parallelLvsDeckSha256 || context.files.find(f=>f.relativePath===parallelLvsDeckPath)?.sha256!==parallelLvsDeckSha256))throw new Error('Unbound parallel-device LVS input');
  if(id.sourceHashes.pvReference && (context.files.find(f=>f.relativePath==='source-cell.sp')?.sha256!==id.sourceHashes.netlist || context.files.find(f=>f.relativePath==='pv-mapping-evidence.json')?.sha256!==id.sourceHashes.pvMappingEvidence))throw new Error('Unbound PV mapping inputs');
  if(!context.files.some(f=>f.relativePath==='cell.gds'))throw new Error('Verified GDS required');await verify();return {valid:true,errors:[],warnings:['Open PDK verification is not foundry signoff.']};
 }catch(error){return {valid:false,warnings:[],errors:[{type:'validation',code:'ACG_PV_INVALID',message:error instanceof Error?error.message:'Invalid PV inputs',stepId:null,retryable:false,details:null}]};}};
 return {moduleId:'acg-pv',async capabilities(){return [];},validate,validateDraft:validate,
  async buildPlan(context){const check=await validate(context);if(!check.valid)throw new Error(check.errors[0].message);const conf=context.job.toolConfigurations.find(t=>t.toolId==='acg-pv-podman');const live=conf && repos.tools.get(conf.id);if(!live || live.executablePath!=='/usr/bin/podman' || live.environmentNames.length!==1 || live.environmentNames[0]!=='XDG_RUNTIME_DIR' || Object.keys(live.environment).length!==1 || live.environment.XDG_RUNTIME_DIR!==bindings.containerStorage.xdgRuntimeDir)throw new Error('PV container environment differs');const workspace=path.join(context.storageRoot,context.job.workspaceRelativePath);const top=context.job.parameters.acgLayoutTop;if(typeof top!=='string')throw new Error('Missing PV layout top');const normalized=await fs.readFile(path.join(workspace,'input/normalized-cell.sp'),'utf8'),cell=await fs.readFile(path.join(workspace,'input/cell.sp'),'utf8');const evidence=JSON.parse(await fs.readFile(path.join(workspace,'input/lef-evidence.json'),'utf8'));const subckt=bindings.schematicSubckt ?? (context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity).cellName;if(evidence.topcell!==top || evidence.gdsSha256!==context.files.find(f=>f.relativePath==='cell.gds')?.sha256 || evidence.subckt!==subckt || cell!==renamePvTop(normalized,subckt,top))throw new Error('PV layout top evidence differs');return buildAcgNativePlan('pv',context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity,workspace,context.job.toolConfigurations,bindings,top);},
  async executeStep(context){await verify();try{return await executeAcgNativeStep(context as CoreStepExecutionContextV1,repos,storage,outcomes);}finally{await verify();}},
  async parseResult(context){await verify();const p=path.join(context.workspacePath,'output/pv/pv_summary.json');const summary=JSON.parse(await fs.readFile(p,'utf8'));const gds=await fs.readFile(path.join(context.workspacePath,'input/cell.gds'));const netlist=await fs.readFile(path.join(context.workspacePath,'input/cell.sp'));
   if(summary.schema_version!==2 || summary.drc?.coverage_schema!=='sky130.open-pdk-drc.v2' || summary.drc?.pass!==true || summary.lvs?.pass!==true || summary.drc.gds_sha256!==hash(gds) || summary.input_sha256?.['/work/input/cell.gds']!==hash(gds) || summary.input_sha256?.['/work/input/cell.sp']!==hash(netlist) || !Array.isArray(summary.drc.decks) || summary.drc.decks.length!==2)throw new Error('PV did not pass complete bound checks');
   if ((context.job.parameters.acgCellgenIdentity as unknown as AcgCellgenIdentity).sourceHashes.pvParallelLvsDeck &&
       (summary.input_sha256?.['/work/input/'+parallelLvsDeckPath]!==parallelLvsDeckSha256 ||
        hash(await fs.readFile(path.join(context.workspacePath,'input',parallelLvsDeckPath)))!==parallelLvsDeckSha256))
    throw new Error('PV parallel-device deck evidence differs');
   for(const [i,name] of ['sky130A_mr','sky130A_feol'].entries()){const d=summary.drc.decks[i];const report=path.join(context.workspacePath,'output/pv',name+'.lyrdb');const deck=i===0?path.join(bindings.pdkRoot!,'libs.tech/klayout/drc/sky130A_mr.drc'):path.join(context.workspacePath,'input/decks/sky130A-feol.lydrc');if(d.deck_sha256!==hash(await fs.readFile(deck)) || d.id!==name || d.status!=='PASS' || d.marker_count!==0 || d.report!==`/work/output/pv/${name}.lyrdb` || hash(await fs.readFile(report))!==d.report_sha256 || JSON.stringify(d.groups)!==JSON.stringify(['FEOL','BEOL','OFFGRID']))throw new Error('PV DRC evidence differs');}
   for(const name of ['reference.klayout.sp','drc-coverage.json','lvs.lvsdb','extracted.klayout.sp','lvs.log']){const output=`/work/output/pv/${name}`;if(summary.output_sha256?.[output]!==hash(await fs.readFile(path.join(context.workspacePath,'output/pv',name))))throw new Error('PV output evidence differs: '+name);}
   if(!Array.isArray(summary.lvs?.named_ports?.expected))throw new Error('Missing LVS named ports');verifyCharPvSummary(Buffer.from(JSON.stringify(summary)),hash(gds),summary.lvs.named_ports.expected);
   if(summary.lvs.status!=='PASS' || summary.lvs.exit_code!==0 || summary.lvs.named_ports?.pass!==true || summary.overall_status!=='PASS' || summary.pass!==true)throw new Error('PV LVS evidence differs');
   return {title:'Open PDK physical verification diagnostic',summary:{diagnostic:true},data:{diagnostic:true,eligible:false},artifactRoles:['pv','drc-report'],parserId:'acg-pv-sky130',parserVersion:'1'};},
  async publishResult(){},async collectArtifacts(){return [{role:'pv',relativePath:'output/pv/pv_summary.json',mediaType:'application/json',required:true,publish:false},...['sky130A_mr','sky130A_feol'].map(n=>({role:'drc-report',relativePath:`output/pv/${n}.lyrdb`,mediaType:'application/xml',required:true,publish:false}))];}
 };
}
