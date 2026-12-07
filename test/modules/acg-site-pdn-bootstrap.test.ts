import {createHash} from 'node:crypto';
import {mkdtemp,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {afterEach,expect,it} from 'vitest';
import {configuredSitePdnAdapter} from '../../server/modules/acgCellgen/sitePdnBootstrap.ts';
import type {Repositories} from '../../server/app/db/repositories.ts';
const roots:string[]=[];
afterEach(async()=>{await Promise.all(roots.splice(0).map(root=>rm(root,{recursive:true,force:true})));});
it('is absent without an administrator configuration and rejects partial configuration',async()=>{
 expect(await configuredSitePdnAdapter({} as Repositories,{})).toBeNull();
 await expect(configuredSitePdnAdapter({} as Repositories,{EDA_ACG_SITE_PDN_CONFIG:'/tmp/config'})).rejects.toThrow('Both');
});
it('requires a hashed admin config and a fixed source closure',async()=>{
 const dir=await mkdtemp(path.join(tmpdir(),'site-pdn-bootstrap-'));roots.push(dir);
 const file=path.join(dir,'config.json'),ref={path:'/absolute/source.py',sha256:'0'.repeat(64)};
 const save=async(value:unknown)=>{const data=JSON.stringify(value);await writeFile(file,data);return {EDA_ACG_SITE_PDN_CONFIG:file,EDA_ACG_SITE_PDN_CONFIG_SHA256:createHash('sha256').update(data).digest('hex')};};
 const q={schemaVersion:'acg.site-pdn-runtime.v1',wrapper:ref,openroad:ref,klayout:ref,fixtureSource:ref,measurementSource:ref,fixtureClosure:[ref],measurementClosure:[ref],timeoutSeconds:300};
 const env=await save(q);expect((await configuredSitePdnAdapter({} as Repositories,env))?.moduleId).toBe('acg-site-pdn');
 await writeFile(file,'{}');await expect(configuredSitePdnAdapter({} as Repositories,env)).rejects.toThrow('hash');
 const broken=await save({...q,fixtureClosure:[{...ref,path:'/other'}]});await expect(configuredSitePdnAdapter({} as Repositories,broken)).rejects.toThrow('not in closure');
});
