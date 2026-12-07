import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import fs from 'node:fs/promises';
import { isDeepStrictEqual } from 'node:util';
import type { AcgCellgenIdentity } from '../../../shared/contracts/acgCellgen.ts';

const run = promisify(execFile);
const probeSha = '0600269cafd6dd38450e3a890df497a635f07b6d55016e10d9e517b8440cef94';
const probePath = new URL('../../../scripts/acg_cellgen/arrangement_replay_probe.py', import.meta.url);
const digest = (bytes:Buffer) => createHash('sha256').update(bytes).digest('hex');

/** Experimental replay applies only to the frozen 9-track NAND2_2 topology. */
export async function deriveArrangementReplay(identity:AcgCellgenIdentity, base:Buffer):Promise<Buffer> {
 if(identity.profile !== 'sky130-legacy' || identity.cellName !== 'sky130_fd_sc_hd__nand2_2' || identity.variables.cell_height_tracks !== 9 || !['fold','interdigit'].includes(identity.variables.tx_arrangement)) throw new Error('Unsupported arrangement replay topology/profile/height');
 if(base.length===0 || base.length>65536)throw new Error('Invalid arrangement base size');
 const probe = await fs.readFile(probePath);
 if(digest(probe)!==probeSha)throw new Error('Arrangement probe source hash differs');
 const script = `import base64,json,sys\ns={}\nexec(compile(base64.b64decode(sys.argv[1]),'<pinned-arrangement>','exec'),s)\nb=json.loads(base64.b64decode(sys.argv[2]))\nif b.get('tech')!='sky130' or b.get('track_num')!=9: raise ValueError('unsupported base profile')\nprint(json.dumps(s['build'](b,sys.argv[3]),separators=(',',':')))\n`;
 const order=identity.variables.tx_arrangement==='fold'?'AABB':'ABAB';
 const {stdout}=await run('/usr/bin/python3',['-I','-c',script,probe.toString('base64'),base.toString('base64'),order],{timeout:10000,maxBuffer:16*1024*1024,env:{LANG:'C.UTF-8'}});
 return Buffer.from(stdout);
}

/** The native export must contain the exact replayed grid and identity, not just a claimed order. */
export function verifyArrangementReplay(expectedBytes:Buffer,actualBytes:Buffer):void {
 const expected=JSON.parse(expectedBytes.toString('utf8')) as Record<string,unknown>;
 const actual=JSON.parse(actualBytes.toString('utf8')) as Record<string,unknown>;
 for(const key of ['cell_name','tech','track_num','cell_fingerprint','source_identity_v2','placement_hash','grid'])if(!isDeepStrictEqual(actual[key],expected[key]) || actual[key]===undefined)throw new Error('Native arrangement replay differs: '+key);
}
