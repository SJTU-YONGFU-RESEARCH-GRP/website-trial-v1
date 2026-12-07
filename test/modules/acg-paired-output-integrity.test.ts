import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {describe,it,expect,vi} from 'vitest';
import {boundedPairedOutput} from '../../server/modules/acgCellgen/pairedNativeRuntime.ts';

describe('paired output verification',()=>{
 it('rejects symbolic-link outputs and same-size changes during a read',async()=>{
  const dir=await fs.mkdtemp(path.join(os.tmpdir(),'paired-output-'));
  const file=path.join(dir,'result.json'),alias=path.join(dir,'alias.json');
  try {
   await fs.writeFile(file,'{"value":1}');await fs.symlink(file,alias);
   await expect(boundedPairedOutput(alias)).rejects.toThrow(/Noncanonical/);
   const original=fs.open.bind(fs);
   const spy=vi.spyOn(fs,'open').mockImplementationOnce(async (...args)=>{
    const h=await original(...args),read=h.read.bind(h);let changed=false;
    h.read=(async (...readArgs:Parameters<typeof h.read>)=>{const result=await read(...readArgs);if(!changed){changed=true;await fs.writeFile(file,'{"value":2}');}return result;}) as typeof h.read;
    return h;
   });
   await expect(boundedPairedOutput(file)).rejects.toThrow(/changed/);spy.mockRestore();
  }finally{vi.restoreAllMocks();await fs.rm(dir,{recursive:true,force:true});}
 });
});
