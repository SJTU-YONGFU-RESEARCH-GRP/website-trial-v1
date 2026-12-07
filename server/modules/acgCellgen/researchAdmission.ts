import {execFile} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import {promisify} from 'node:util';
import type {AcgPairFile} from '../../../shared/contracts/acgPairedIbex.ts';
import {verifiedFile} from './diagnosticConfig.ts';

const exec=promisify(execFile);
const verifierPath=fileURLToPath(new URL('../../../scripts/acg_cellgen/research_admission.py',import.meta.url));
export interface ResearchVerificationContext {admission:AcgPairFile;python:AcgPairFile;verifier:AcgPairFile;physicalRegistry?:AcgPairFile;characterizationRegistry?:AcgPairFile;geometryRegistry?:AcgPairFile;sitePdnRegistries?:Record<'reference'|'treatment',AcgPairFile>;sitePdnSources?:Record<'scoped'|'geometry'|'common',AcgPairFile>}
export interface ResearchVerification {schemaVersion:'acg.paired-research-verification.v1';available:boolean;planSha256:string;admissionSha256:string;checks:Array<{branch:string;capability:string;status:string;reason?:string;verifiedDffEventTables?:Array<{master:string;events:number;maxRelativeDifference:number;clockOutput?:Record<'rise'|'fall',{delayPs:number;slewPs:number}>;asyncLowPulse?:{control:{pin:string};failPs:number;passPs:number;stateEvidence?:AcgPairFile;repeatedEndpointRuns?:number;observationWindow?:{minimumWindowPs:number;tooShort:string[]}};asyncAssertion?:{delayPs:number;slewPs:number};inputLoadsPf?:{direct:Record<string,number>;independent:Record<string,number>};dataSetupHoldPs?:Record<string,[number,number]>;asyncRelease?:{passingPs:{recovery:number;removal:number};stateRuns?:Partial<Record<'recovery'|'removal',number>>};clockPulseWidths?:Partial<Record<'high'|'low',{failPassPs:[number,number];repeats:number;source:AcgPairFile;observationWindow?:{minimumWindowPs:number;minimumObservableWidthPs?:number;tooShort:string[]}}>>;quietLeakage?:{states:number;maximumWatts:number;maxRelativeDifference:number};selectedLiberty:AcgPairFile}>}>}
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
export function validateResearchContext(x:unknown):asserts x is ResearchVerificationContext {
 if(!object(x)||!Object.keys(x).every(k=>['admission','python','verifier','physicalRegistry','characterizationRegistry','geometryRegistry','sitePdnRegistries','sitePdnSources'].includes(k))||!['admission','python','verifier'].every(k=>Object.hasOwn(x,k)))throw new Error('Invalid research verification context');
 for(const k of ['admission','python','verifier',...['physicalRegistry','characterizationRegistry','geometryRegistry'].filter(k=>Object.hasOwn(x,k))]){
  const r=x[k];if(!object(r)||Object.keys(r).sort().join(',')!=='path,sha256'||typeof r.path!=='string'||!path.isAbsolute(r.path)||typeof r.sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.sha256))throw new Error('Invalid research pinned reference');
 }
 if(Boolean(x.sitePdnRegistries)!==Boolean(x.sitePdnSources))throw new Error('Complete SITE/PG authority required');
 for(const [key,names] of [['sitePdnRegistries',['reference','treatment']],['sitePdnSources',['scoped','geometry','common']]] as const){
  if(x[key]===undefined)continue;const group=x[key];if(!object(group)||Object.keys(group).sort().join(',')!==[...names].sort().join(','))throw new Error('Invalid SITE/PG authority');
  for(const name of names){const r=group[name];if(!object(r)||Object.keys(r).sort().join(',')!=='path,sha256'||typeof r.path!=='string'||!path.isAbsolute(r.path)||typeof r.sha256!=='string'||!/^[a-f0-9]{64}$/.test(r.sha256))throw new Error('Invalid SITE/PG reference');}
 }
 if((x.verifier as unknown as AcgPairFile).path!==verifierPath)throw new Error('Research verifier is not the installed authoritative helper');
}
/** Uses the same Python implementation as native admission; no shell or inherited environment. */
export async function verifyResearchAdmission(plan:AcgPairFile,context:ResearchVerificationContext):Promise<ResearchVerification> {
 validateResearchContext(context);
 const refs=[plan,context.admission,context.python,context.verifier,...(context.physicalRegistry?[context.physicalRegistry]:[]),...(context.characterizationRegistry?[context.characterizationRegistry]:[]),...(context.geometryRegistry?[context.geometryRegistry]:[]),...(context.sitePdnRegistries?Object.values(context.sitePdnRegistries):[]),...(context.sitePdnSources?Object.values(context.sitePdnSources):[])];
 await Promise.all(refs.map(r=>verifiedFile(r,64*1024*1024)));
 const argv=[context.verifier.path,'--admission',context.admission.path,'--admission-sha256',context.admission.sha256,'--plan',plan.path,'--plan-sha256',plan.sha256,...(context.physicalRegistry?['--physical-registry',context.physicalRegistry.path,'--physical-registry-sha256',context.physicalRegistry.sha256]:[]),...(context.characterizationRegistry?['--characterization-registry',context.characterizationRegistry.path,'--characterization-registry-sha256',context.characterizationRegistry.sha256]:[]),...(context.geometryRegistry?['--geometry-registry',context.geometryRegistry.path,'--geometry-registry-sha256',context.geometryRegistry.sha256]:[]),...(context.sitePdnRegistries&&context.sitePdnSources?Object.entries({...context.sitePdnRegistries,...context.sitePdnSources}).flatMap(([key,ref])=>['--site-'+key,ref.path,'--site-'+key+'-sha256',ref.sha256]):[])];
 const r=await exec(context.python.path,argv,{timeout:context.characterizationRegistry?90000:15000,maxBuffer:1024*1024,killSignal:'SIGKILL',env:{PATH:'/usr/bin:/bin',LC_ALL:'C',HOME:'/nonexistent',PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1'}});
 const v:unknown=JSON.parse(r.stdout);
 if(!object(v)||v.schemaVersion!=='acg.paired-research-verification.v1'||v.error||v.planSha256!==plan.sha256||v.admissionSha256!==context.admission.sha256||typeof v.available!=='boolean'||!Array.isArray(v.checks)||v.checks.length!==8)throw new Error('Invalid authoritative research verification');
 const seen=new Set<string>();
 for(const check of v.checks){
  if(!object(check)||!['reference','treatment'].includes(String(check.branch))||!['selectedInterface','geometryPhysical','measuredCharacterization','sitePdn'].includes(String(check.capability))||!['pass','missing','unsupported','mismatch'].includes(String(check.status)))throw new Error('Invalid research capability check');
  const key=check.branch+'/'+check.capability;if(seen.has(key))throw new Error('Duplicate research capability');seen.add(key);
 }
 if(v.available!==v.checks.every(c=>(c as Record<string,unknown>).status==='pass'))throw new Error('Research availability inconsistent with proofs');
 const characterization=v.checks.find(check=>check.branch==='treatment' && check.capability==='measuredCharacterization');
 if(context.characterizationRegistry && characterization?.status==='missing' &&
    String(characterization.reason).startsWith('selected Liberty measurements absent:')){
  const script=path.join(path.dirname(verifierPath),'m02_selected_dff_energy_tables.py');
  const args=[script,...[context.characterizationRegistry,context.admission,plan].map(ref=>JSON.stringify(ref))];
  const result=await exec(context.python.path,args,{timeout:90000,maxBuffer:1024*1024,killSignal:'SIGKILL',
   env:{PATH:'/usr/bin:/bin',LC_ALL:'C',HOME:'/nonexistent',PYTHONNOUSERSITE:'1',PYTHONDONTWRITEBYTECODE:'1',M02_LIBCHARX_PYTHON:process.env.M02_LIBCHARX_PYTHON}});
  const replay=JSON.parse(result.stdout);
  if(replay.status==='mismatch'){
   characterization.status='mismatch';
   characterization.reason=replay.measurement==='clockOutput' ? 'Selected DFF clock-to-Q timing differs' : replay.measurement==='asyncLowPulse' ? 'Selected DFF asynchronous pulse width differs' : replay.measurement==='asyncAssertion' ? 'Selected DFF assertion delay or slew differs' : replay.measurement==='inputLoad' ? 'Selected DFF input capacitance differs' : replay.measurement==='dataSetupHold' ? 'Selected DFF data timing differs' : replay.measurement==='staticLeakage' ? 'Selected DFF leakage view differs' : replay.measurement==='clockPulseWidth' ? 'Selected DFF clock width differs' : replay.measurement==='asyncRelease' ? 'Selected DFF release timing differs' : 'Selected DFF event-power view differs';
  }else if(replay.status==='checked' && Array.isArray(replay.proofs)){
   if(replay.proofs.length)characterization.verifiedDffEventTables=replay.proofs;
  }else throw Error('Invalid DFF event-power replay');
 }
 await Promise.all(refs.map(r=>verifiedFile(r,64*1024*1024)));
 return v as unknown as ResearchVerification;
}
