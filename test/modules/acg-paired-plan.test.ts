import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {afterEach,describe,expect,it} from 'vitest';
import {validatePairedNativeEvidence} from '../../server/modules/acgCellgen/pairedRepository.ts';
import {loadPairedIbexPlan,pairedIbexAvailability} from '../../server/modules/acgCellgen/pairedPlan.ts';
const sha=(x:string)=>createHash('sha256').update(x).digest('hex');
let directory='';
afterEach(async()=>{if(directory)await rm(directory,{recursive:true,force:true});});
async function fixture(){
 directory=await mkdtemp(path.join(tmpdir(),'paired-ibex-'));
 const file=async(name:string,value:string)=>{const p=path.join(directory,name);await writeFile(p,value);return {path:p,sha256:sha(value)};};
 const common=Object.fromEntries(await Promise.all(['rtl','sdc','toolchain','flow','technology','gds','masterList','activity'].map(async key=>[key,await file(key,key)])));
 const plan={schemaVersion:'acg.paired-ibex-plan.v1',common,branches:{reference:{liberty:await file('ref.lib','r'),lef:await file('ref.lef','r')},treatment:{liberty:await file('treat.lib','t'),lef:await file('treat.lef','t')}}};
 const save=async()=>file('plan.json',JSON.stringify(plan));return {plan,save};
}
describe('paired Ibex frozen plan',()=>{
 it('checks common files and returns precise unavailable gates even for a structurally valid plan',async()=>{
  const {save}=await fixture(),ref=await save();expect((await loadPairedIbexPlan(ref)).schemaVersion).toBe('acg.paired-ibex-plan.v1');
  const availability=await pairedIbexAvailability(ref);expect(availability.available).toBe(false);expect(availability.reasons.join(' ')).toMatch(/abutment.*support.*GDS/);
 });
 it('rejects branch-specific scripts and tampered frozen data',async()=>{
  const {plan,save}=await fixture();Object.assign(plan.branches.treatment,{script:plan.common.flow});await expect(loadPairedIbexPlan(await save())).rejects.toThrow(/Only Liberty and LEF/);
  delete (plan.branches.treatment as {script?:unknown}).script;const ref=await save();await writeFile(plan.common.gds.path,'tampered');await expect(loadPairedIbexPlan(ref)).rejects.toThrow(/changed/);
 });
 it('rejects changed branch, library, output hashes and nonzero route DRC',async()=>{
  const {save}=await fixture(),plan=await loadPairedIbexPlan(await save());
  const hashes=Object.fromEntries(['gds','def','spef','sta','route-drc-metrics'].map(k=>[k,sha(k)]));
  const evidence={schemaVersion:'acg.paired-ibex.provenance.v1',planSha256:sha('plan'),branch:'reference',selectedLibertySha256:plan.branches.reference.liberty.sha256,selectedLefSha256:plan.branches.reference.lef.sha256,commonGdsSha256:plan.common.gds.sha256,renderedSDCsha256:plan.common.sdc.sha256,artifacts:Object.fromEntries(Object.entries(hashes).map(([k,v])=>[k,{sha256:v}]))};
  const check=(e:Record<string,unknown>=evidence,route:Record<string,unknown>={detailedroute__route__drc_errors:0},h=hashes)=>validatePairedNativeEvidence(plan,sha('plan'),'reference',{routerDrcCount:0},route,e,h);
  expect(()=>check()).not.toThrow();expect(()=>check({...evidence,branch:'treatment'})).toThrow(/provenance/);
  expect(()=>check({...evidence,selectedLibertySha256:sha('wrong')})).toThrow(/provenance/);
  expect(()=>check(evidence,{detailedroute__route__drc_errors:1})).toThrow(/DRC/);
  expect(()=>check(evidence,{},hashes)).toThrow(/DRC/);
  expect(()=>check(evidence,{detailedroute__route__drc_errors:0},{...hashes,gds:sha('tampered')})).toThrow(/hash/);
 });

});
