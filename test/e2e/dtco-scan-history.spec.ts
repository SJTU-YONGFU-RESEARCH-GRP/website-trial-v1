import { test, expect } from '@playwright/test';

test('Results selects persisted scan and polls its real DTO shape', async ({page})=>{
 let reads=0;
 await page.route('**/api/dtco/scans', async route=>route.fulfill({json:{data:[{id:'scan-a',status:'running',createdAt:'2026-01-01T00:00:00Z'},{id:'scan-b',status:'succeeded',createdAt:'2026-01-02T00:00:00Z'}]}}));
 await page.route('**/api/dtco/scans/*', async route=>{
  const id=route.request().url().split('/').pop()!; reads++;
  await route.fulfill({json:{data:{id,status:'running',runs:[{id:`run-${id}`,widthUm:1,lengthUm:.5,seed:1,status:'running',artifacts:[]}]}}});
 });
 await page.goto('/dtco');
 await expect(page.getByRole('heading',{name:'Configure NMOS W/L scan'})).toBeVisible();
 await page.getByRole('tab',{name:'Results'}).click();
 const select=page.getByRole('combobox',{name:'Scan history'}); await expect(select).toBeVisible();
 await expect(page.getByRole('button',{name:'run-scan-a'})).toBeVisible();
 await select.selectOption('scan-b');
 await expect(page.getByRole('button',{name:'run-scan-b'})).toBeVisible();
 await expect.poll(()=>reads,{timeout:8000}).toBeGreaterThanOrEqual(3);
 await expect(page.getByRole('heading',{name:'Quadratic response surface'})).toBeVisible();
});

test('Results cancels the selected batch and refreshes its status',async({page})=>{
 let cancelled=false, calls=0;
 await page.route('**/api/dtco/scans',route=>route.fulfill({json:{data:[{id:'scan-cancel',status:cancelled?'cancelled':'running',createdAt:'2026-01-01T00:00:00Z'}]}}));
 await page.route('**/api/dtco/scans/scan-cancel',route=>route.fulfill({json:{data:{id:'scan-cancel',status:cancelled?'cancelled':'running',runs:[]}}}));
 await page.route('**/api/dtco/scans/scan-cancel/cancel',route=>{calls++; cancelled=true;return route.fulfill({json:{data:{id:'scan-cancel',status:'cancelled'}}});});
 await page.goto('/dtco'); await page.getByRole('tab',{name:'Results'}).click();
 await page.getByRole('button',{name:'Cancel scan',exact:true}).click();
 await expect(page.getByText('Status: cancelled',{exact:true})).toBeVisible();
 await expect(page.getByRole('button',{name:'Cancel scan',exact:true})).toHaveCount(0);
 expect(calls).toBe(1);
});

test('mock scan results: ranking, weights, plot reopening, and failed stage', async ({page}) => {
 const errors: string[] = [];
 page.on('pageerror', error => errors.push(`page: ${error.message}`));
 page.on('console', message => { if (message.type() === 'error') errors.push(`console: ${message.text()}`); });
 await page.route(url => url.pathname.startsWith('/api/'), route => route.fulfill({json:{data:[]}}));
 await page.route('**/api/auth/me', route => route.fulfill({json:{data:{user:{id:'mock',username:'mock-user',role:'admin'},csrfToken:'mock'}}}));
 const points = [
  {widthUm:1,lengthUm:.15,measured:{wns:1,power:1,area:1}},
  {widthUm:2,lengthUm:.15,measured:{wns:2,power:3,area:3}},
 ];
 const runs = points.flatMap((point, i) => [0,1,2].map(seed => ({...point,id:`mock-${i}-${seed}`,seed,status:'succeeded',artifacts:[]})));
 runs.push({id:'mock-failed',widthUm:3,lengthUm:.15,seed:0,status:'failed',artifacts:[],stages:[{kind:'S4',status:'failed',errorCode:'DRC_LVS_FAIL'}]} as typeof runs[number]);
 await page.route('**/api/dtco/scan/options', route => route.fulfill({json:{data:{available:false,reason:'Mock fixture',lock:null}}}));
 await page.route('**/api/dtco/scans',route=>route.fulfill({json:{data:[{id:'mock-analysis',status:'failed',createdAt:'2026-01-01T00:00:00Z'}]}}));
 await page.route('**/api/dtco/scans/mock-analysis',route=>route.fulfill({json:{data:{id:'mock-analysis',status:'failed',runs}}}));
 await page.goto('/dtco');
 await page.getByRole('tab',{name:'Results'}).click();
 await page.getByRole('button',{name:'mock-failed'}).click();
 await page.getByText('Details for run mock-failed').click();
 await expect(page.getByText('S4: failed · DRC_LVS_FAIL')).toBeVisible();
 const summary=page.getByText('Measured ranking and Pareto analysis');
 await summary.click();
 const plot=page.getByLabel('Measured Pareto scatter: WNS versus power');
 await expect(plot.locator('.js-plotly-plot')).toBeVisible();
 const ranking=page.locator('details').filter({has:summary}).locator('table tbody tr');
 await expect(ranking.first().locator('td').nth(1)).toHaveText('1');
 await page.getByLabel('WNS (ns) weight').fill('10');
 await expect(ranking.first().locator('td').nth(1)).toHaveText('2');
 await summary.click();
 await expect(plot).toHaveCount(0);
 await summary.click();
 await expect(plot.locator('.js-plotly-plot')).toBeVisible();
 await page.waitForTimeout(500);
 expect(errors).toEqual([]);
});
