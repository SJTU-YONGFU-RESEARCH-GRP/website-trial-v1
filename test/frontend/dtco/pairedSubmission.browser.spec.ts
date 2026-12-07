import {test,expect} from '@playwright/test';
const hash='a'.repeat(64),options={available:true,reasons:[],planSha256:hash,scopeNotice:'Test-only ready dependency fixture'};
async function mount(page:import('@playwright/test').Page){await page.goto('/');await page.evaluate(async()=>{const host=document.createElement('div');document.body.append(host);const module=await import('/test/frontend/dtco/pairedSubmissionHarness.tsx');module.mount(host);});return page.getByRole('region',{name:'Paired lifecycle test'});}
test('test-only retry/refresh coalescing uses CSRF and the same unresolved key',async({page})=>{
 let calls=0;const keys:string[]=[];let release!:()=>void;const gate=new Promise<void>(r=>release=r);
 await page.route('**/api/acg-cellgen/paired-options',r=>r.fulfill({json:{data:options}}));
 await page.route('**/api/acg-cellgen/paired-runs',async r=>{calls++;keys.push(r.request().postDataJSON().idempotencyKey);expect(r.request().headers()['x-csrf-token']).toBe('test-only-csrf');if(calls===1)return r.abort('failed');await gate;return r.fulfill({json:{data:{id:'accepted-test-only',status:'queued',planSha256:hash}}});});
 const view=await mount(page),state=view.locator('pre');await expect(state).toContainText('"available":true');
 await view.getByText('Submit',{exact:true}).click();await expect(state).toContainText('"busy":false');await expect(state).not.toContainText('"error":null');
 await view.getByText('Refresh',{exact:true}).click();await expect(state).toContainText('"loading":false');await view.getByText('Submit',{exact:true}).click();await expect(state).toContainText('"busy":true');await view.getByText('Submit',{exact:true}).click();expect(calls).toBe(2);release();await expect(state).toContainText('"submitted":"accepted-test-only"');expect(keys[0]).toBe(keys[1]);await expect(state).toContainText('"changed":1');
});
test('test-only owner change ignores deferred prior-owner options and submit completion',async({page})=>{
 let owner='a',releaseOld!:()=>void,releaseB!:()=>void;const old=new Promise<void>(r=>releaseOld=r),b=new Promise<void>(r=>releaseB=r);let reads=0,posts=0;
 await page.route('**/api/acg-cellgen/paired-options',async r=>{const captured=owner;reads++;if(captured==='a'&&reads>1)await old;if(captured==='b')await b;await r.fulfill({json:{data:{...options,scopeNotice:`private-${captured}`}}}).catch(()=>{});});
 await page.route('**/api/acg-cellgen/paired-runs',async r=>{posts++;await old;await r.fulfill({json:{data:{id:'private-a-run',status:'queued',planSha256:hash}}}).catch(()=>{});});
 const view=await mount(page),state=view.locator('pre');await expect(state).toContainText('private-a');await view.getByText('Submit',{exact:true}).click();await expect(state).toContainText('"busy":true');await view.getByText('Refresh',{exact:true}).click();owner='b';await view.getByText('Switch owner',{exact:true}).click();await expect(state).toContainText('"options":null');await expect(state).not.toContainText('private-a');await view.getByText('Submit',{exact:true}).click();expect(posts).toBe(1);releaseOld();await expect(state).toContainText('"changed":0');await expect(state).toContainText('"submitted":null');releaseB();await expect(state).toContainText('private-b');await expect(state).not.toContainText('private-a');
});
test('test-only unavailable and failed option refresh never sends a request',async({page})=>{
 let reads=0,posts=0;await page.route('**/api/acg-cellgen/paired-options',r=>++reads===1?r.fulfill({json:{data:{...options,available:false,reasons:['Actual closure unavailable']}}}):r.fulfill({status:503,json:{error:{message:'Temporary failure',code:'TEST'}}}));await page.route('**/api/acg-cellgen/paired-runs',r=>{posts++;return r.abort();});
 const view=await mount(page),state=view.locator('pre');await expect(state).toContainText('Actual closure unavailable');await view.getByText('Submit',{exact:true}).click();await view.getByText('Refresh',{exact:true}).click();await expect(state).toContainText('Temporary failure');await view.getByText('Submit',{exact:true}).click();expect(posts).toBe(0);
});
test('test-only DTCO Input submits into the existing shared sibling comparison and cancels',async({page})=>{
 const {options:dtcoOptions}=await import('./fixtures');let status='queued',submitted=false;const errors:string[]=[];page.on('pageerror',x=>errors.push(x.message));
 await page.route(/^http:\/\/[^/]+\/api\//,async r=>{const path=new URL(r.request().url()).pathname;const json=(data:unknown)=>r.fulfill({json:{schemaVersion:'eda.api.v1',data}});
 if(path==='/api/auth/me')return json({user:{id:'test-only-paired-owner',username:'test-only-paired-owner',role:'user',allowedModules:['acg','dtco']},csrfToken:'test-only-csrf'});
 if(path==='/api/dtco/options')return json(dtcoOptions);
 if(path==='/api/acg-cellgen/paired-options')return json(options);
 if(path==='/api/acg-cellgen/paired-runs'&&r.request().method()==='POST'){submitted=true;return json({id:'test-only-pair',status,planSha256:hash});}
 if(path==='/api/acg-cellgen/paired-runs/test-only-pair/cancel'){status='cancelled';return json({id:'test-only-pair',status,planSha256:hash});}
 if(path==='/api/acg-cellgen/paired-runs')return json(submitted?[{id:'test-only-pair',status,planSha256:hash,createdAt:'2026-11-18T00:00:00Z',finishedAt:null,branches:['reference','treatment'].map(kind=>({kind,status:status==='queued'?'pending':'cancelled',errorCode:null,result:null}))}]:[]);
 if(path==='/api/acg-cellgen/options')return json({available:false,reason:'Test-only unavailable',controls:{},profiles:[],researchNotice:'Test-only'});
 if(path==='/api/acg-cellgen/research-diagnostics')return json({entries:[]});
 if(path==='/api/acg-cellgen/golden-pv')return json({available:false,reason:'Test-only unavailable checker',scope:'checker-regression-official-controls',eligibleForCandidateQualification:false,cells:[]});
 return json([]);});
 await page.goto('/dtco?workflow=paired-ibex');const input=page.getByRole('tabpanel',{name:'Input',exact:true});await expect(input.getByRole('button',{name:'Submit paired Ibex run',exact:true})).toBeEnabled();await expect(input.getByText('Frozen comparison plan SHA-256:',{exact:false})).not.toBeVisible();await input.getByRole('button',{name:'Submit paired Ibex run',exact:true}).click();const results=page.getByRole('tabpanel',{name:'Results',exact:true}),comparison=results.getByRole('region',{name:'Selected result comparison',exact:true});await expect(comparison.locator('thead th')).toHaveCount(3);await expect(comparison).toContainText('Unavailable · no verified paired native result');await expect(results.locator('details.dtco-combined-details')).not.toHaveAttribute('open');await comparison.getByRole('button',{name:'Cancel paired run',exact:true}).first().click();await expect(comparison).toContainText('cancelled');await expect(comparison.getByRole('button',{name:'Cancel paired run',exact:true})).toHaveCount(0);expect(errors).toEqual([]);
});
test('test-only pending refresh blocks stale-plan submit and uses the replacement plan',async({page})=>{
 let reads=0,posts=0,seen='';let release!:()=>void;const gate=new Promise<void>(r=>release=r),next='b'.repeat(64);
 await page.route('**/api/acg-cellgen/paired-options',async r=>{const first=++reads===1;if(!first)await gate;return r.fulfill({json:{data:{...options,planSha256:first?hash:next}}});});
 await page.route('**/api/acg-cellgen/paired-runs',r=>{posts++;seen=r.request().postDataJSON().planSha256;return r.fulfill({json:{data:{id:'new-plan-test',status:'queued',planSha256:seen}}});});
 const view=await mount(page),state=view.locator('pre');await expect(state).toContainText(hash);await view.getByText('Refresh',{exact:true}).click();await expect(state).toContainText('"loading":true');await view.getByText('Submit',{exact:true}).click();expect(posts).toBe(0);release();await expect(state).toContainText(next);await view.getByText('Submit',{exact:true}).click();await expect(state).toContainText('new-plan-test');expect(seen).toBe(next);
});
