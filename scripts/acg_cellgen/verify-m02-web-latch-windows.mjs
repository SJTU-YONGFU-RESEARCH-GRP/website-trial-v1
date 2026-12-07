import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import Fastify from 'fastify';
import {chromium} from 'playwright';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {makeRepositories} from '../../server/app/db/repositories.ts';
import {StorageService} from '../../server/app/storage/storage.ts';
import {registerCandidateRoutes} from '../../server/modules/acgCellgen/candidateRoutes.ts';
import {withClockObservationGaps,withLatchPulseProgress} from '../../server/modules/acgCellgen/candidateEventProgress.ts';
import {DtcoCandidateQualification} from '../../src/pages/dtco/DtcoCandidateQualification.tsx';

const release = path.resolve(process.argv[2]);
const read = async file => JSON.parse(await fs.readFile(file,'utf8'));
const family = await read(path.resolve(release,process.argv[3] ?? 'web-selected-event-power-v1/fast-challenge-interior/interior-family-readback.json'));
const selections = await read(path.join(release,'delivered-web-qualifications.json'));
const results = {};
const browser = await chromium.launch();
try {
for (const [coordinate, selection] of Object.entries(selections)) {
  const web = await read(path.join(release,selection.path));
  const directory = path.dirname(web.verification.path);
  const storageRoot = path.resolve(directory,'../../../..');
  const db = new DatabaseSync(path.join(path.dirname(storageRoot),'isolated.sqlite'),{readOnly:true});
  const app = Fastify();
  try {
    const repos = makeRepositories({sqlite:db});
    const storage = new StorageService(storageRoot);
    await storage.openExistingRoot();
    const owner = db.prepare('SELECT owner_id FROM acg_candidate_preparations WHERE id=?').get(web.candidate).owner_id;
    app.addHook('onRequest', async request=>{request.edaUser=repos.users.get(owner);});
    registerCandidateRoutes(app,repos,storage,null);
    const response = await app.inject({url:'/api/acg-cellgen/candidates/'+web.candidate+'/qualification'});
    assert.equal(response.statusCode,200,response.body);
    const row = response.json().data.find(item=>item.id===path.basename(directory));
    assert.equal(row.available,false);
    assert.equal(row.checks.filter(c=>c.status==='pass').length,7);
    const {latchPulseProgress:progress,...formal} = row;
    assert.equal(progress.master,(await read(web.latchReadback.path)).master);
    const expected = family.coordinates[coordinate];
    assert.equal(expected.candidate,row.candidateId);
    const expectedWidths = Object.keys(expected.widths).map(Number).sort((a,b)=>a-b);
    const measured = process.argv[3] ? progress.windows : progress.windows.filter(s=>expectedWidths.includes(s.widthPs));
    assert.deepEqual(measured.map(s=>s.widthPs),expectedWidths);
    const html = renderToStaticMarkup(createElement(DtcoCandidateQualification,{row,readOnly:true,busy:false}));
    const verification = await read(web.verification.path);
    const table = verification.checks.find(c=>c.branch==='treatment' && c.capability==='measuredCharacterization');
    assert.equal(row.dffClockObservationGaps?.length,2);
    for(const gap of row.dffClockObservationGaps) {
      const native=table.verifiedDffEventTables.find(cell=>cell.master===gap.master).clockPulseWidths.low;
      assert.equal(gap.level,'low');
      assert.deepEqual([gap.failedPs,gap.passedPs],native.failPassPs);
      assert.equal(gap.requiredPs,native.observationWindow.minimumWindowPs);
      const cell=html.split('<strong>'+gap.master+'</strong>')[1].split('</li>')[0];
      assert.ok(cell.includes('Minimum low clock pulse width unverified.'));
      assert.ok(cell.includes('Capture failed at '+gap.failedPs+' ps and passed at '+gap.passedPs+' ps.'));
    }
    const {dffClockObservationGaps:removed,...bare}=row;
    const stored=JSON.parse(db.prepare('select result_json from acg_candidate_qualification where id=?').get(row.id).result_json);
    for(const result of [null,JSON.stringify({...stored,verificationRef:{...stored.verificationRef,path:'/incorrect'}}),
                         JSON.stringify({...stored,qualificationPlanRef:{sha256:'wrong-plan'}})]) {
      assert.equal(await withClockObservationGaps(storage,bare,result),bare);
    }
    const latch = html.split('<strong>'+progress.master+'</strong>')[1].split('</li>')[0];
    assert.ok(latch.includes('<details><summary>Measured gate pulse widths</summary>'));
    for (const win of measured) {
      assert.equal(win.requiredPs,family.settingsByWidth[win.widthPs].minimumDurationSeconds*1e12);
      assert.ok(latch.includes('<td>'+win.widthPs+' ps</td>'));
      for (const key of ['challengeDelayPs','challengeSlewPs']) {
        if (process.argv[3] || win[key] !== undefined) assert.equal(win[key],family.settingsByWidth[win.widthPs][key] ?? undefined);
      }
      for (const side of ['direct','independent']) {
        const native = expected.widths[win.widthPs].paths[side];
        assert.deepEqual(win[side],{endpoint:native.endpoint,availablePs:native.availableSampledSeconds*1e12});
        assert.ok(latch.includes(win[side].endpoint+' ('+Number(win[side].availablePs.toFixed(2))+' ps observed)'));
      }
    }
    const page = await browser.newPage();
    try {
      await page.setContent(html);
      await page.getByText('Qualification evidence · eight checks',{exact:true}).click();
      for(const gap of row.dffClockObservationGaps) {
        const cell=page.getByText(gap.master,{exact:true}).locator('..');
        assert.ok(await cell.getByText('Minimum low clock pulse width unverified.',{exact:true}).isVisible());
      }
      const summary = page.getByText('Measured gate pulse widths',{exact:true});
      const table = summary.locator('..').getByRole('table',{includeHidden:true});
      assert.equal(await table.isVisible(),false);
      await summary.click();
      assert.equal(await table.isVisible(),true);
      assert.equal(await table.getByRole('row').count(),progress.windows.length+1);
      for (const win of progress.windows) {
        const cells = table.getByRole('row').filter({has:page.getByRole('cell',{name:win.widthPs+' ps',exact:true})}).getByRole('cell');
        assert.equal(await cells.nth(1).innerText(),win.challengeDelayPs === undefined ? 'Unrecorded' : win.challengeDelayPs+' ps');
        assert.equal(await cells.nth(2).innerText(),win.challengeSlewPs === undefined ? 'Unrecorded' : win.challengeSlewPs+' ps');
      }
      await summary.click();
      assert.equal(await table.isVisible(),false);
    } finally {await page.close();}
    assert.equal(await withLatchPulseProgress(storage,formal,'different-plan'),formal);
    const scratch = await fs.mkdtemp(path.join(os.tmpdir(),'m02-latch-window-'));
    try {
      const service = new StorageService(scratch);
      await service.initialize();
      const folder = service.resolve(path.relative(storageRoot,directory));
      await fs.mkdir(path.join(folder,'selected-latch-snapshots'),{recursive:true});
      assert.equal(await withLatchPulseProgress(service,formal,web.plan.sha256),formal);
      const pointer = await read(path.join(directory,'selected-latch-progress.json'));
      const record = await read(path.join(directory,'selected-latch-snapshots',pointer.sha256+'.json'));
      for (const change of [
        r=>{r.candidate='wrong-candidate';},r=>{r.check='wrong-check';},r=>{r.master='unselected_master';},
        r=>{r.windows[0].direct={endpoint:'held',availablePs:0};},r=>{r.windows.reverse();},r=>{r.windows[0].challengeDelayPs=-1;},()=>{}
      ]) {
        const altered=structuredClone(record);
        change(altered);
        const bytes=JSON.stringify(altered);
        const sha256=createHash('sha256').update(bytes).digest('hex');
        await fs.writeFile(path.join(folder,'selected-latch-snapshots',sha256+'.json'),bytes+(bytes===JSON.stringify(record)?' ':''));
        await fs.writeFile(path.join(folder,'selected-latch-progress.json'),JSON.stringify({sha256}));
        assert.equal(await withLatchPulseProgress(service,formal,web.plan.sha256),formal);
      }
    } finally {await fs.rm(scratch,{recursive:true,force:true});}
    results[coordinate]={candidate:row.candidateId,check:row.id,formalPassed:7,eligible:row.eligibleForFlow,browserExpandedAndCollapsed:true,dffClockObservationGaps:row.dffClockObservationGaps,progress};
  } finally {await app.close();db.close();}
}
} finally {await browser.close();}
console.log(JSON.stringify(results,null,2));
