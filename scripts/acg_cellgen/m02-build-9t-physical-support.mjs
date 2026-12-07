import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import * as fs from 'node:fs/promises';
import path from 'node:path';
import { verifiedFile } from '../../server/modules/acgCellgen/diagnosticConfig.ts';
import { assembleCandidateGds } from '../../server/modules/acgCellgen/candidateGdsAssembly.ts';

const [library, scopePath, output] = process.argv.slice(2);
const receipt = JSON.parse(await fs.readFile(path.join(library,'receipt.json'),'utf8'));
assert(['h9-v095','h9-v105'].includes(receipt.coordinate));
const assembly = receipt.preparation.assembly;
assert.equal(receipt.preparation.status,'constructed');
const scopeBytes = await fs.readFile(scopePath);
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
const root = path.resolve(output);
await fs.mkdir(root,{mode:0o700,recursive:true});
const scope = JSON.parse(scopeBytes);
assert.equal(scope.status,'SCOPED_CONTEXT_PV_PASS');
for (const role of ['tapContext','fillerContext']) {
  const context = JSON.parse(await verifiedFile(scope[role]));
  assert.equal(context.status,'SCOPED_R0_CONTEXT_PV_PASS');
  assert.equal(context.drc.length,2);
  for (const deck of context.drc) {
    assert.equal(deck.markerCount,0);
    await verifiedFile(deck.report);
  }
}
const repair = JSON.parse(await verifiedFile(scope.supportGeometryRepair));
const baseline = (await verifiedFile(assembly.lef)).toString('utf8');
const site = receipt.settings.assembly.expectedSite;
assert.equal(site,'acg_sky130_research_w30_h2700');
// Express a rail made of adjacent rectangular polygons as one full-width RECT
// plus its exact upper/lower overhangs. The candidate resolver reads RECT rails.
function tapRails(macro, width) {
  return macro.replace(/(LAYER met1 ;\n)((?:[ \t]+POLYGON [^;]+;\n)+)/g,(_,layer,body) => {
    const boxes = body.trim().split('\n').map(line => {
      const points = line.trim().slice(8).split(';')[0].trim().split(/\s+/).map(Number);
      assert.equal(points.length,8);
      const xs = points.filter((_,i)=>i%2===0), ys = points.filter((_,i)=>i%2===1);
      assert(xs.every(Number.isFinite) && ys.every(Number.isFinite));
      assert.equal(new Set(xs).size,2);
      assert.equal(new Set(ys).size,2);
      for (let i=0;i<4;i++) {
        const j=(i+1)%4;
        assert((xs[i]===xs[j]) !== (ys[i]===ys[j]));
      }
      assert.equal(new Set(xs.map((v,i)=>v+','+ys[i])).size,4);
      return [Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
    }).sort((a,b)=>a[0]-b[0]);
    assert.equal(boxes[0][0],0);
    assert.equal(boxes.at(-1)[2],width);
    for (let i=1;i<boxes.length;i++) assert.equal(boxes[i-1][2],boxes[i][0]);
    const lo=Math.max(...boxes.map(b=>b[1])), hi=Math.min(...boxes.map(b=>b[3]));
    assert(lo<hi);
    const result=[[0,lo,width,hi]];
    for (const [left,bottom,right,top] of boxes) {
      if (bottom<lo) result.push([left,bottom,right,lo]);
      if (top>hi) result.push([left,hi,right,top]);
    }
    return layer+result.map(coords=>'      RECT '+coords.join(' ')+' ;\n').join('');
  });
}
const macros = [];
const candidates = [];
const bindings = [];
for (const entry of repair.repairs) {
  assert(['fill','tap'].includes(entry.role));
  const lef = (await verifiedFile(entry.lef)).toString('utf8');
  const names = [...lef.matchAll(/^MACRO (\w+)\s*$/gm)].map(m => m[1]);
  assert.equal(names.length,1);
  const [master] = names;
  const role = entry.role === 'fill' ? 'filler' : 'well_tap';
  const klass = role === 'filler' ? 'CORE SPACER' : 'CORE WELLTAP';
  const start = lef.indexOf('MACRO '+master+'\n'), end = lef.indexOf('\nEND '+master+'\n',start);
  assert(start >= 0 && end > start);
  const macro = lef.slice(start,end+'\nEND '.length+master.length);
  assert(macro.includes('CLASS '+klass+' ;') && macro.includes('SITE '+site+' ;'));
  const size = /^\s*SIZE\s+([\d.]+) BY ([\d.]+) ;/m.exec(macro);
  assert(size && Number(size[1])*1000===entry.widthNm && Number(size[2])===2.7);
  assert(!baseline.includes('MACRO '+master+'\n'));
  const normalized = role === 'well_tap' ? tapRails(macro,Number(size[1])) : macro;
  macros.push(normalized.replace('MACRO '+master,'MACRO '+master+'\n PROPERTY ACG_SUPPORT_ROLE "'+role+'" ;\n PROPERTY ACG_RAILS "VDD,VSS,met1" ;'));
  candidates.push({master,gds:entry.gds});
  bindings.push({master,role,widthNm:entry.widthNm,lef:entry.lef,gds:entry.gds});
}
assert.equal(bindings.filter(x=>x.role==='well_tap').length,1);
assert(bindings.some(x=>x.role==='filler' && x.widthNm===30));
assert.equal(new Set(bindings.map(x=>x.master)).size,bindings.length);
assert(/END LIBRARY\s*$/.test(baseline));
const bytes = Buffer.from(baseline.replace(/END LIBRARY\s*$/,macros.join('\n')+'\nEND LIBRARY\n'));
const lef = {path:path.join(root,'research-support.lef'),sha256:sha(bytes)};
const union = await assembleCandidateGds({...receipt.settings.assembly.gds,
  baselineGds:[assembly.commonGds],candidates,
  requiredMasters:[...receipt.preparation.items.map(x=>x.actualMaster),...candidates.map(x=>x.master)].sort(),
  outputParent:root,outputName:'gds'});
await fs.writeFile(lef.path,bytes);
await fs.writeFile(path.join(root,'physical-support.json'),JSON.stringify({point:receipt.coordinate,source:assembly.manifest,
  context:{path:await fs.realpath(scopePath),sha256:sha(scopeBytes)},scope:scope.scope,
  bindings,lef,commonGds:union.commonGds,gdsManifest:union.manifest,eligible:false},null,2)+'\n');
console.log(receipt.coordinate,bindings.length,'physical support masters added');
