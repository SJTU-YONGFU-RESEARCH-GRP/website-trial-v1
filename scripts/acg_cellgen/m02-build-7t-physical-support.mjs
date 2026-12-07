import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import { createHash } from 'node:crypto';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { assembleCandidateGds } from '../../server/modules/acgCellgen/candidateGdsAssembly.ts';

const [library,scopeFile,output]=process.argv.slice(2);
const sha=bytes=>createHash('sha256').update(bytes).digest('hex');
const receipt=JSON.parse(await fs.readFile(path.join(library,'receipt.json')));
assert(['h7-v095','h7-v105'].includes(receipt.coordinate));
const assembly=receipt.preparation.assembly;
const manifest=JSON.parse(await verifiedFile(assembly.manifest));
const sb=await fs.readFile(scopeFile);
const scope=JSON.parse(sb);
const neighbor=JSON.parse(await fs.readFile(path.join(path.dirname(scopeFile),'generation.json'))).neighbor;
const inv=manifest.selection.cells.find(c=>c.masterName==='sky130_inverter_w2_0');
function timestampIndependent(bytes) {
  const copy=Buffer.from(bytes);
  for(let pos=0;pos<copy.length;){
    const size=copy.readUInt16BE(pos);
    assert(size>=4 && size%2===0 && pos+size<=copy.length,'Invalid GDS record');
    const kind=copy[pos+2];
    if(kind===1 || kind===5){
      assert(size===28 && copy[pos+3]===2,'Invalid GDS date record');
      copy.fill(0,pos+4,pos+size);
    }
    pos+=size;
  }
  return copy;
}
const neighborRecords=timestampIndependent(await verifiedFile(neighbor));
assert(neighborRecords.equals(timestampIndependent(await verifiedFile(inv.gds))),'Support row neighbor geometry differs');
const neighborMatch={scopeNeighbor:neighbor,selectedNeighbor:inv.gds,recordsWithoutDatesSha256:sha(neighborRecords)};
for(const d of scope.drc){assert.equal(d.markerCount,0);await verifiedFile(d.report);}
assert.equal(scope.drc.length,2);
for(const file of [scope.context,scope.cdl,scope.lvs]) await verifiedFile(file);
const site=receipt.settings.assembly.expectedSite;
assert.equal(site,'acg_sky130_research_w30_h2100');
const baseline=(await verifiedFile(assembly.lef)).toString();
const macros=[];
const candidates=[];
for(const b of scope.bindings){
  const macro=(await verifiedFile(b.lef)).toString();
  assert(macro.startsWith('MACRO '+b.master+'\n') && macro.endsWith('END '+b.master+'\n'));
  assert(macro.includes('SITE '+site+' ;') && !baseline.includes('MACRO '+b.master+'\n'));
  macros.push(macro);
  candidates.push({master:b.master,gds:b.gds});
}
assert.equal(candidates.length,7);
assert(/END LIBRARY\s*$/.test(baseline));
const out=path.resolve(output);
await fs.mkdir(out,{recursive:true,mode:0o700});
const bytes=Buffer.from(baseline.replace(/END LIBRARY\s*$/,macros.join('\n')+'END LIBRARY\n'));
const lef={path:path.join(out,'research-support.lef'),sha256:sha(bytes)};
await fs.writeFile(lef.path,bytes);
const union=await assembleCandidateGds({...receipt.settings.assembly.gds,baselineGds:[assembly.commonGds],
  candidates,requiredMasters:[...receipt.preparation.items.map(i=>i.actualMaster),...candidates.map(c=>c.master)].sort(),
  outputParent:out,outputName:'gds'});
await fs.writeFile(path.join(out,'physical-support.json'),JSON.stringify({point:receipt.coordinate,source:assembly.manifest,
  neighborMatch,context:{path:await fs.realpath(scopeFile),sha256:sha(sb)},scope:scope.scope,bindings:scope.bindings,
  lef,commonGds:union.commonGds,gdsManifest:union.manifest,eligible:false},null,2)+'\n');
