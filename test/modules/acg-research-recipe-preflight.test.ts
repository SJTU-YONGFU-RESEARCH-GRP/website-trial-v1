import {describe,it,expect,afterEach} from 'vitest';
import {mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {researchLibraryPreflight} from '../../server/modules/acgCellgen/researchLibraryPreflight.ts';
import type {AcgExperimentalCatalog} from '../../server/modules/acgCellgen/experimentalCatalog.ts';
const dirs:string[]=[];
afterEach(()=>{for(const d of dirs.splice(0))rmSync(d,{recursive:true,force:true});});
const ref={path:'/fixed/private',sha256:'a'.repeat(64)};
const cfg={imageDigest:'b'.repeat(64),nativeProfile:ref,pdkInventory:ref,generation:{config:ref,rules:ref,netlist:ref},assets:Object.fromEntries(['pvDriver','pvTopCheck','pvFeolDeck','lefWriter','lefLayerMap','lefProfile','modelInventory','modelVariant'].map(k=>[k,ref]))};
function fixture(selector='cell7',master='m7',fn='INV',profiles=true){
 const dir=mkdtempSync(join(tmpdir(),'recipe-preflight-'));dirs.push(dir);
 const make=(height:number)=>{const path=join(dir,`${height}.json`),data=JSON.stringify({schemaVersion:'acg.research-library-manifest.v1',height,items:[{selector,master,function:fn}]});writeFileSync(path,data);return {path,sha256:createHash('sha256').update(data).digest('hex')};};
 const m7=make(7),m9=make(9),coords=['h7-v095','h7-v105','h9-v095','h9-v105'];
 const group={id:'r',label:'r',points:Object.fromEntries(coords.map((c,i)=>[c,{manifest:i<2?m7:m9,settings:{nativeProfiles:profiles?{[ref.sha256]:ref}:{}},qualification:ref}]))} as any;
 const catalog={catalogSha256:'c'.repeat(64),entries:new Map([[7,{ref,config:cfg}],[9,{ref,config:cfg}]]),cells:new Map([['cell7',{id:'cell7',master:'m7',function:'INV',subckt:'s7',height:7,ref,config:cfg}]])} as unknown as AcgExperimentalCatalog;
 return {group,catalog};
}
const controls={arrangement:'fold',count:1,phase:0} as const;
describe('recipe dispatch preflight',()=>{
 it('reports every unsupported master and coordinate without paths',async()=>{const f=fixture('unsupported','missing','DFF');const r=await researchLibraryPreflight(f.group,f.catalog,controls);expect(r.ready).toBe(false);expect(r.issues).toHaveLength(4);expect(r.issues.every(i=>i.master==='missing'&&i.code==='unsupported')).toBe(true);expect(JSON.stringify(r)).not.toContain('/');});
 it('checks actual per-cell identity profile, master, height and controls',async()=>{const f=fixture();let r=await researchLibraryPreflight(f.group,f.catalog,controls);expect(r.issues.map(i=>i.coordinate)).toEqual(['h9-v095','h9-v105']);f.group.points['h7-v095'].settings.nativeProfiles={};r=await researchLibraryPreflight(f.group,f.catalog,controls);expect(r.issues).toContainEqual(expect.objectContaining({coordinate:'h7-v095',master:'m7',code:'native-profile-missing'}));r=await researchLibraryPreflight(f.group,f.catalog,{...controls,count:2});expect(r.issues).toHaveLength(4);expect(r.issues.every(i=>i.code==='catalog-entry-unavailable')).toBe(true);const bad=fixture('cell7','other','INV');r=await researchLibraryPreflight(bad.group,bad.catalog,controls);expect(r.issues[0].code).toBe('requirement-mismatch');});
 it('retains v1 selector behavior and verifies actual identity profile',async()=>{const f=fixture('inverter','legacy_inv','INV');expect((await researchLibraryPreflight(f.group,f.catalog,controls)).ready).toBe(true);f.group.points['h9-v105'].settings.nativeProfiles={};expect((await researchLibraryPreflight(f.group,f.catalog,controls)).issues).toEqual([expect.objectContaining({coordinate:'h9-v105',code:'native-profile-missing'})]);});
});
