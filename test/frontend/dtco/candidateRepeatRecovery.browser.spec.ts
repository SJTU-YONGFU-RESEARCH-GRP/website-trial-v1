import {expect,test} from '@playwright/test';
import {options} from './fixtures';

test('Results restores both paired runs in a fresh browser session without submitting during recovery',async({browser,baseURL})=>{
  const posts:string[]=[];
  const row={id:'pair-a',candidateId:'candidate',runIds:['pair-a','pair-b'],
    runs:[{id:'pair-a',status:'running'},{id:'pair-b',status:'queued'}],
    status:'running',reproducibility:'pending',interaction:'pending',m2Acceptance:'pending',comparison:null,code:null};
  for(let visit=0;visit<3;visit++){
    const context=await browser.newContext({baseURL});
    let release!:()=>void;
    const gate=new Promise<void>(resolve=>{release=resolve;});
    try{
      const page=await context.newPage();
      await page.route(new RegExp('^http://[^/]+/api/'),async route=>{
        const path=new URL(route.request().url()).pathname;
        const send=(data:unknown)=>route.fulfill({json:{schemaVersion:'eda.api.v1',data}});
        if(route.request().method()==='POST')posts.push(path);
        if(path.endsWith('/auth/me'))return send({user:{id:'owner',username:'owner',role:'user',allowedModules:['acg','dtco']},csrfToken:'fixture'});
        if(path.endsWith('/dtco/options'))return send(options);
        if(path.endsWith('/candidate-options'))return send({available:true,templates:[]});
        if(path.endsWith('/candidates'))return send([{id:'candidate',status:'constructed',workflowIds:[],issues:[]}]);
        if(path.endsWith('/candidate/paired-options'))return send({candidateId:'candidate',available:true,reasons:[]});
        if(path.endsWith('/candidate/paired-repeats')){await gate;return send(visit===2?null:row);}
        if(path.endsWith('/paired-repeats/pair-a'))return send(row);
        if(path.endsWith('/research-diagnostics'))return send({entries:[]});
        if(path.endsWith('/golden-pv'))return send({available:false,cells:[]});
        if(path.endsWith('/research-library-options'))return send({available:false,groups:[]});
        if(path.endsWith('/paired-options'))return send({available:false,reasons:[]});
        if(path.endsWith('/options')||path.endsWith('/experimental-options'))return send({available:false,controls:{},profiles:[],heights:[],nfetVth0Scales:[]});
        return send([]);
      });
      await page.goto('/dtco',{waitUntil:'domcontentloaded'});
      await page.getByRole('tab',{name:'Results',exact:true}).click();
      const section=page.getByRole('region',{name:'Candidate library preparation'});
      await expect(section.getByRole('button',{name:'Run paired Ibex',exact:true})).toBeEnabled();
      const submit=section.getByRole('button',{name:'Submit two paired Ibex runs'});
      await expect(submit).toBeDisabled();
      release();
      if(visit===2){
        await expect(submit).toBeEnabled();
        await expect(section.getByRole('button',{name:'View paired run 2'})).toHaveCount(0);
        continue;
      }
      await expect(section.getByText('Paired runs in progress')).toBeVisible();
      await expect(section.getByRole('button',{name:'View paired run 2'})).toBeVisible();
      await section.getByText('Repeat verification details').click();
      await expect(section).toContainText('Run 1: running · pair-a');
      await expect(section).toContainText('Run 2: queued · pair-b');
      await expect(submit).toBeDisabled();
    }finally{release();await context.close();}
  }
  expect(posts).toEqual([]);
});
