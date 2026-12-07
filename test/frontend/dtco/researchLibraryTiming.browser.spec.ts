import {expect, test} from '@playwright/test';
import {options} from './fixtures';
import {qualificationPublicCheck} from '../../../server/modules/acgCellgen/candidateQualificationMessages';

test('research library shows timing issues and hands all eight archived workflows to candidate preparation',async({page})=>{
  const cells = ['inv','nand2','buf','conb0','conb1','latch_n','dff_reset','dff_set'];
  const ids = cells.map(cell => 'archived-' + cell);
  const submitted: unknown[] = [];
  const master='research_nand_dff_reset_v1';
  const message='Timing group declared outside a pin.';
  await page.route(new RegExp("^http://[^/]+/api/"),async route=>{
    const path=new URL(route.request().url()).pathname;
    const send=(data:unknown)=>route.fulfill({json:{schemaVersion:'eda.api.v1',data}});
    if(path.endsWith('/auth/me'))return send({user:{id:'library-owner',username:'library-owner',role:'user',allowedModules:['acg','dtco']},csrfToken:'fixture'});
    if(path.endsWith('/candidate-options'))return send({available:true,templates:[{id:'ibex',label:'Ibex',profile:'sky130-legacy',gdsAssemblyConfigured:true}],interactionGroups:[]});
    if(path.endsWith('/candidates') && route.request().method()==='POST'){
      submitted.push(route.request().postDataJSON());
      return send({id:'candidate-1'});
    }
    if(path.endsWith('/candidates'))return send(submitted.length ? [{
      id:'candidate-1',templateId:'ibex',workflowIds:ids,status:'constructed',issues:[]
    }] : []);
    if(path.endsWith('/candidate-1/qualification')){
      const latch='research_hierarchical_latch';
      const masters=new Set([master,latch]);
      const check=qualificationPublicCheck({branch:'treatment',capability:'measuredCharacterization',status:'missing',
        reason:'selected Liberty measurements absent: '+[...masters].join(',')},masters,new Set([latch]),new Set([master]));
      return send([{id:'check-1',candidateId:'candidate-1',status:'checked',available:false,checks:[check]}]);
    }
    const id=path.split('/').pop()!;
    if(path.includes('/workflows/') && ids.includes(id))return send({
      id,profile:'sky130-legacy',cellName:cells[ids.indexOf(id)],status:'awaiting-qualification',
      variables:{cell_height_tracks:7,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'fold',vth0Scale:1.05},
      stages:['generate','model-variant','lef','pv','char-bridge'].map(kind=>({kind,status:'succeeded',artifacts:[]}))
    });
    if(path.endsWith('/dtco/options'))return send(options);
    if(path.endsWith('/research-diagnostics'))return send({entries:[]});
    if(path.endsWith('/research-library-options'))return send({available:true,groups:[{id:'routed-ibex',label:'Routed Ibex',coordinates:['h7-v105']}]});
    if(path.endsWith('/research-library-preparations'))return send({id:'timing-check',status:'constructed',items:cells.map((master,index)=>({master,workflowId:ids[index],status:'complete',progress:{completed:5,total:5,kind:'char-bridge',status:'succeeded',jobId:'test-char',message:null}})),assembly:{status:'constructed',eligible:false,outputs:{commonGds:{path:'/research/common.gds',sha256:'a'.repeat(64)}},dffTimingIssues:[{master,message}]}});
    if(path.endsWith('/research-library-preparations/archived-missing'))return send({
      id:'archived-missing',status:'constructed',items:[{master:'inv',workflowId:'unavailable',status:'complete'}],assembly:{status:'constructed'}
    });
    if(path.endsWith('/workflows/unavailable'))return route.fulfill({status:404,json:{error:{message:'Workflow unavailable'}}});
    if(path.endsWith('/research-library-preparations/sample-09'))return send({id:'sample-09',status:'failed',items:[{master:'latch_n',status:'failed',progress:{completed:4,total:5,kind:'char-bridge',status:'failed',jobId:'failed-char',message:'Missing expected measurement'}}]});
    if(path.endsWith('/golden-pv'))return send({available:false,cells:[]});
    if(path.endsWith('/experimental-options')||path.endsWith('/acg-cellgen/options'))return send({available:false,controls:{},profiles:[],heights:[],nfetVth0Scales:[]});
    return send([]);
  });
  await page.goto('/dtco');
  await page.getByRole('tab',{name:'Results',exact:true}).click();
  const card=page.getByTestId('research-library-build-card');
  await expect(card.getByLabel('Research group')).toHaveValue('routed-ibex');
  await expect(card.getByLabel('Coordinate', { exact: true })).toHaveValue('h7-v105');
  const request = page.waitForRequest(req => req.method()==='POST' && req.url().endsWith('/research-library-preparations'));
  await card.getByRole('button',{name:'Build research library',exact:true}).click();
  expect((await request).postDataJSON()).toEqual({groupId:'routed-ibex',coordinate:'h7-v105'});
  await expect(card.getByRole('row').filter({hasText:'inv'})).toContainText('5/5 · Characterization · succeeded');
  await expect(card.getByRole('row').filter({hasText:'inv'}).getByRole('link',{name:'View job'})).toHaveAttribute('href','/jobs/test-char');
  await card.getByText('Library files').click();
  await expect(card.getByText('/research/common.gds')).toBeVisible();
  await expect(card.getByRole('listitem')).toHaveText(master+': '+message);
  const handoff = card.getByRole('button',{name:'Select library workflows for qualification'});
  await handoff.click();
  const candidate = page.getByRole('region',{name:'Candidate library preparation'});
  await expect(candidate).toContainText('8 compatible cell workflow(s) selected');
  expect(submitted).toHaveLength(0);
  await candidate.getByRole('button',{name:'Prepare candidate library'}).click();
  await expect.poll(()=>submitted.length).toBe(1);
  expect(submitted[0]).toMatchObject({templateId:'ibex',workflowIds:[...ids].sort()});
  const details=candidate.locator('details').filter({has:page.getByText('Qualification evidence · eight checks',{exact:true})});
  const latchAction=details.getByRole('listitem').filter({hasText:'research_hierarchical_latch'});
  const resetAction=details.getByRole('listitem').filter({hasText:master});
  await expect(candidate.getByText('Missing evidence; qualification pending',{exact:true})).toBeVisible();
  await expect(latchAction).toBeHidden();
  await details.locator('summary').click();
  await expect(latchAction).toContainText('minimum high gate pulse width');
  await expect(latchAction).not.toContainText('event power');
  await expect(resetAction).toContainText('independently verified event power');
  await expect(resetAction).not.toContainText('gate pulse');
  await expect(candidate.getByRole('button',{name:'Run paired Ibex',exact:true})).toBeDisabled();
  await card.getByLabel('Preparation ID').fill('archived-missing');
  await card.getByRole('button',{name:'Open preparation'}).click();
  await expect(card.getByTestId('research-library-build-status')).toContainText('archived-missing');
  await handoff.click();
  await expect(card.getByRole('alert')).toBeVisible();
  await expect(candidate).toContainText('8 compatible cell workflow(s) selected');
  expect(submitted).toHaveLength(1);
  await card.getByLabel('Preparation ID').fill('sample-09');
  await card.getByRole('button',{name:'Open preparation'}).click();
  const result=card.getByTestId('research-library-build-status');
  await expect(result).toContainText('4/5 · Characterization · failed');
  await expect(result).toContainText('Missing expected measurement');
  await expect(handoff).toHaveCount(0);
  await expect(result).not.toContainText('h7-v105');
  await expect(result.getByRole('link',{name:'View job'})).toHaveAttribute('href','/jobs/failed-char');
});
