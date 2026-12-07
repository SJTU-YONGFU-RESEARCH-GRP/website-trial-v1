import { expect, test } from '@playwright/test';
import fs from 'node:fs/promises';
import { options } from './fixtures';
import type { AcgPairedReadRun, AcgPairedReadBranch } from '../../../shared/contracts/acgPairedIbex';

// Explicit intercepted UI fixtures only: no ACG/native execution or server session.
const plan = 'b'.repeat(64);
function branch(kind: 'reference'|'treatment', fmaxMHz: number): AcgPairedReadBranch {
 return {kind,status:'succeeded',errorCode:null,result:{metrics:{wnsNs:0,tnsNs:0,powerW:kind==='reference'?.1:.09,areaUm2:kind==='reference'?12:11,irDropV:.01,minimumClockPeriodNs:1000/fmaxMHz,fmaxMHz},timing:{clockName:'core_clk',method:'static-timing-clock-minimum-period',periodUnit:'ns',frequencyUnit:'MHz',artifactSha256:'a'.repeat(64)},provenance:{planSha256:plan,libertySha256:kind==='reference'?'ec0e1067a35c8bf20b11e58d1e8ac53326067e4dac84a125cc1b917a3518d0d9':'c'.repeat(64),lefSha256:'d'.repeat(64),commonGdsSha256:'e'.repeat(64),sdcSha256:'f'.repeat(64)},artifacts:[{id:`test-only-gds-${kind}`,role:'gds',sha256:'a'.repeat(64),sizeBytes:10,downloadUrl:`/api/artifacts/test-only-gds-${kind}/download`}]}};
}
const pair: AcgPairedReadRun = {id:'test-only-pair',planSha256:plan,status:'succeeded',createdAt:'2026-11-17T00:00:00Z',finishedAt:null,branches:[branch('reference',86.81),branch('treatment',91.72)]};
const dir=process.env.DTCO_PAIRED_EVIDENCE_DIR ?? '/home/duhaochen/AI-Core-Workshop/evidence/acg-paired-results-browser-20261119-side-by-side';
test('paired Results select none/one/siblings and suppress partial/unverified charts', async({page})=>{
 test.setTimeout(70_000);
 await fs.mkdir(dir,{recursive:true});
 let runs=[structuredClone(pair)];const calls:{path:string;method:string}[]=[],errors:string[]=[];
 page.on('pageerror',error=>errors.push(error.message));
 await page.route(/^http:\/\/[^/]+\/api\//,async route=>{
  const path=new URL(route.request().url()).pathname;calls.push({path,method:route.request().method()});
  const json=(data:unknown)=>route.fulfill({json:{schemaVersion:'eda.api.v1',data}});
  if(path==='/api/auth/me')return json({user:null,csrfToken:'test-only-not-a-session'});
  if(path==='/api/dtco/options')return json(options);
  if(path==='/api/acg-cellgen/research-diagnostics')return json({entries:[]});
  if(path==='/api/acg-cellgen/options')return json({available:false,reason:'Test-only unavailable',controls:{},profiles:[],researchNotice:'Test-only'});
  if(path==='/api/acg-cellgen/paired-runs')return json(runs);
  if(path==='/api/acg-cellgen/experimental-options')return json({available:false,reason:'Test-only unavailable generation',profile:'sky130-legacy',cellName:'sky130_inverter',heights:[],nfetVth0Scales:[]});
  if(path==='/api/acg-cellgen/golden-pv')return json({available:false,reason:'UI fixture only',scope:'checker-regression-official-controls',eligibleForCandidateQualification:false,cells:[]});
  if(path.includes('/preview'))return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#27334a"/><text x="20" y="90" fill="white">TEST-ONLY GDS PREVIEW FIXTURE</text></svg>'});
  return json([]);
 });
 const results=page.getByRole('tabpanel',{name:'Results',exact:true});
 const radars=results.getByRole('img',{name:/Same-plan paired Ibex PPA radar:/});
 const radar=radars.first();
 const comparison=results.getByRole('region',{name:'Selected result comparison',exact:true});
 async function openResults(){await page.goto('/dtco');await page.getByRole('tab',{name:'Results',exact:true}).click();await expect(results.getByRole('button',{name:'Select results…',exact:true})).toBeVisible();}
 async function select(kinds:string[]){await results.getByRole('button',{name:'Select results…',exact:true}).click();for(const kind of kinds)await results.getByRole('checkbox',{name:new RegExp(`paired:test-only-pair:${kind}\\)`)}).check();await results.getByLabel('Search DTCO results').press('Escape');}
 async function decodePreviews(count:number){const imgs=comparison.locator('.dtco-gds-card img');await expect(imgs).toHaveCount(count);for(const img of await imgs.all()){await img.scrollIntoViewIfNeeded();await expect.poll(()=>img.evaluate((el:HTMLImageElement)=>el.complete&&el.naturalWidth>0)).toBe(true);}}
 await openResults();await expect(comparison).toHaveCount(0);await expect(results.locator('.dtco-gds-card')).toHaveCount(0);await expect(radar).toHaveCount(0);
 await select(['reference']);await expect(comparison.locator('thead th')).toHaveCount(2);await expect(comparison).toContainText('86.81');await expect(comparison).not.toContainText('91.72');await decodePreviews(1);
 expect(calls.some(c=>c.path.includes('test-only-gds-treatment/preview'))).toBe(false);await expect(results.locator('details.dtco-combined-details')).not.toHaveAttribute('open');await expect(radar).toHaveCount(0);
 await results.getByRole('button',{name:'1 result selected',exact:true}).click();await results.getByRole('checkbox',{name:/paired:test-only-pair:treatment\)/}).check();await results.getByLabel('Search DTCO results').press('Escape');
 await expect(comparison.locator('thead th')).toHaveCount(3);await expect(comparison).toContainText('91.72');await decodePreviews(2);
 const details=results.locator('details.dtco-combined-details');await expect(details).not.toHaveAttribute('open');await expect(radar).not.toBeVisible();await details.locator(':scope > summary').click();await radar.scrollIntoViewIfNeeded();await expect(radar).toBeVisible();
 await expect(details.locator('figcaption').filter({hasText:'Reference (official) · PPA radar'})).toBeVisible();await expect(details.locator('figcaption').filter({hasText:'Treatment · PPA radar'})).toBeVisible();
 await expect(details).toContainText('The selected branches use different timing libraries.');
 await expect(details).toContainText('-10% vs reference');
 await expect(details).toContainText('-8.33% vs reference');
 await expect(details).toContainText('+5.66% vs reference');
 await expect(radars).toHaveCount(2);
 const svgBounds=await radar.evaluate(svg=>Array.from(svg.querySelectorAll('text')).map(el=>{const b=el.getBBox();return {text:el.textContent,x:b.x,y:b.y,width:b.width,height:b.height,inside:b.x>=0&&b.y>=0&&b.x+b.width<=300&&b.y+b.height<=300};}));expect(svgBounds.every(x=>x.inside)).toBe(true);
 const desktopBounds=await radar.evaluate(svg=>{const r=svg.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width,height:r.height,viewport:window.innerWidth};});expect(desktopBounds.width).toBeGreaterThan(0);expect(desktopBounds.width).toBeLessThanOrEqual(440);
 const pairBounds=await radars.evaluateAll(elements=>elements.map(el=>{const r=el.getBoundingClientRect();return {top:r.top,left:r.left,right:r.right};}));expect(Math.abs(pairBounds[0].top-pairBounds[1].top)).toBeLessThan(2);expect(pairBounds[1].left).toBeGreaterThanOrEqual(pairBounds[0].right);
 await radar.locator('../..').screenshot({path:dir+'/siblings-desktop.png'});
 await page.setViewportSize({width:390,height:844});await radar.scrollIntoViewIfNeeded();await expect(radar).toBeVisible();
 const mobileBounds=await radar.evaluate(svg=>{const r=svg.getBoundingClientRect();return {left:r.left,right:r.right,width:r.width,viewport:window.innerWidth,withinViewport:r.left>=0&&r.right<=window.innerWidth};});expect(mobileBounds.withinViewport).toBe(true);await page.screenshot({path:dir+'/siblings-mobile.png'});
 await results.getByRole('button',{name:'Clear',exact:true}).click();await expect(comparison).toHaveCount(0);await expect(results.locator('.dtco-gds-card')).toHaveCount(0);await expect(details).toHaveCount(0);
 runs=[{...structuredClone(pair),status:'failed',branches:[branch('reference',86.81),{kind:'treatment',status:'failed',errorCode:'TEST_ONLY_FAILURE',result:null}]}];await openResults();await select(['reference','treatment']);await expect(comparison).toContainText('Unavailable');await expect(comparison).toContainText('TEST_ONLY_FAILURE');await decodePreviews(1);await details.locator(':scope > summary').click();await expect(radar).toHaveCount(0);
 runs=[structuredClone(pair)];runs[0].branches[1].result!.provenance.planSha256='mismatched-test-only-plan';await openResults();await select(['reference','treatment']);await details.locator(':scope > summary').click();await expect(radar).toHaveCount(0);
 await expect(details).not.toContainText('The selected branches use different timing libraries.');
 const operatingMode = {notice:'Test operating conditions',activityModel:'propagated',activityPolicySha256:'1'.repeat(64),fullAsyncModeAvailable:false as const};
 const lock = '3'.repeat(64);
 for (const mismatch of ['missing GDS','different activity policy','different activity model','different staged lock']) {
  runs=[structuredClone(pair)];
  const [reference,treatment]=runs[0].branches.map(item=>item.result!);
  reference.operatingMode={...operatingMode};
  treatment.operatingMode={...operatingMode};
  if(mismatch==='missing GDS') treatment.artifacts=[];
  if(mismatch==='different activity policy') treatment.operatingMode.activityPolicySha256='2'.repeat(64);
  if(mismatch==='different activity model') treatment.operatingMode.activityModel='fixed';
  if(mismatch==='different staged lock') {
   for(const result of [reference,treatment]) {
    result.sharedLock={commonSha256:lock};
    result.stagedFinal={commonLockSha256:lock,finalSealSha256:'4'.repeat(64),reproducibility:'pending',interaction:'pending',m2Acceptance:'pending'};
   }
   treatment.stagedFinal!.commonLockSha256='5'.repeat(64);
  }
  await openResults();await select(['reference','treatment']);await details.locator(':scope > summary').click();
  await expect(comparison).toContainText('91.72');await expect(details).toContainText('PPA radar unavailable');await expect(radars,mismatch).toHaveCount(0);
 }
 const second=structuredClone(pair);
 second.id='test-only-repeat';
 for (const branch of second.branches) {
  const gds=branch.result!.artifacts[0];
  gds.id='second-'+gds.id;
  gds.downloadUrl='/api/artifacts/'+gds.id+'/download';
 }
 runs=[structuredClone(pair),second];
 await openResults();
 await results.getByRole('button',{name:'Select results…',exact:true}).click();
 for (const run of runs) {
  for (const branch of run.branches) {
   await results.getByRole('checkbox',{name:new RegExp('paired:'+run.id+':'+branch.kind)}).check();
  }
 }
 await results.getByLabel('Search DTCO results').press('Escape');
 await expect(comparison.locator('thead th')).toHaveCount(5);
 await decodePreviews(4);
 for (const run of runs) for (const branch of run.branches) {
  expect(calls.some(call=>call.path.includes(branch.result!.artifacts[0].id+'/preview'))).toBe(true);
 }
 await details.locator(':scope > summary').click();
 await expect(radars).toHaveCount(4);
 for (const run of runs) await expect(details.getByRole('heading',{name:new RegExp('PPA radar.*'+run.id)})).toBeVisible();
 expect(errors).toEqual([]);expect(calls.filter(c=>c.method!=='GET')).toEqual([]);
 await fs.writeFile(dir+'/receipt.json',JSON.stringify({scope:'Intercepted browser UI fixtures only; no native jobs, real artifact/PPA qualification, production DB/session changes, or backend authorization proof.',passed:true,checks:['none renders no main comparison/GDS/details','one renders only own measurements and decoded preview','two siblings share main comparison and own decoded previews','details initially collapsed','same-plan verified siblings radar+legend visible and SVG text bounded','desktop radar width at most 440px','390px radar inside viewport','Clear removes comparison/GDS/details','partial branch unavailable, no chart','mismatched plan suppresses chart','four selected records decode all four preview fixtures and show both run-specific radar pairs','zero page errors and nonGET requests'],svgBounds,desktopBounds,mobileBounds,calls,pageErrors:errors,screenshots:['siblings-desktop.png','siblings-mobile.png']},null,2)+'\n');
});
