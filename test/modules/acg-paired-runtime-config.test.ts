import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {describe,it,expect} from 'vitest';
import {createConfiguredPairedNativeBootstrap} from '../../server/modules/acgCellgen/pairedNativeRuntime.ts';
import {loadPairedRuntimeConfig} from '../../server/modules/acgCellgen/pairedRuntimeConfig.ts';

describe('paired private bootstrap',()=>{
 it('is absent by default and rejects incomplete configuration',async()=>{
  expect(await createConfiguredPairedNativeBootstrap({} as never,{})).toBeNull();
  await expect(createConfiguredPairedNativeBootstrap({} as never,{EDA_ACG_PAIRED_CONFIG_PATH:'/tmp/missing'})).rejects.toThrow(/path and hash/);
 });
 it('rejects a changed administrator configuration and an invalid schema',async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'paired-config-'));
  try {const filename=path.join(dir,'config.json'),data=JSON.stringify({schemaVersion:'acg.paired-runtime-config.v1'});await fs.writeFile(filename,data);
   await expect(loadPairedRuntimeConfig({path:filename,sha256:'0'.repeat(64)})).rejects.toThrow(/hash/);
   await expect(loadPairedRuntimeConfig({path:filename,sha256:createHash('sha256').update(data).digest('hex')})).rejects.toThrow(/configuration/);
  } finally {await fs.rm(dir,{recursive:true,force:true});}
 });
});
