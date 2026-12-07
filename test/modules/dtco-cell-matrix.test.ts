import {afterEach,describe,it,expect,vi} from 'vitest';
import {createElement} from 'react';import {renderToStaticMarkup} from 'react-dom/server';
import {cellMatrixAvailability} from '../../src/pages/dtco/cellMatrixOptions';
import {CellMatrixSubmission,activeCellMatrix} from '../../src/pages/dtco/cellMatrixSubmission';
import {DtcoCellArchitectureInput} from '../../src/pages/dtco/DtcoCellArchitectureInput';
import {DtcoCellMatrixProgress} from '../../src/pages/dtco/DtcoCellMatrixProgress';
import {DtcoLibraryPreparationProgress} from '../../src/pages/dtco/DtcoLibraryPreparationProgress';
import {cellMatrixResultIds,pairedRepeatResultIds} from '../../src/pages/dtco/cellMatrixResultIds';
import {interactionGroupBlocked} from '../../src/pages/dtco/DtcoInteractionGroupReadiness';
import type {CellMatrixState} from '../../src/pages/dtco/useDtcoCellMatrix';
import {submitCellInteractionSubmission,readCellInteractionSubmission,cancelCellInteractionSubmission} from '../../src/api/cellArchitecture';
import {setApiCsrfToken} from '../../src/api/client';
import type {AcgInteractionSubmissionRequest,AcgInteractionSubmissionView,AcgLibraryPreparationView} from '../../shared/contracts/acgInteractionSubmission';
import type {AcgExperimentalOptions} from '../../shared/contracts/acgCellgen';
// Trusted DTO/UI fixtures only; no native execution or scientific acceptance.
const fixed={cellName:'sky130_inverter' as const,txArrangement:'fold' as const,pinAccessCount:1 as const,pinOffsetPhase:0 as const};
const variables={cell_height_tracks:7 as const,pin_access_count:1 as const,pin_offset_phase:0 as const,tx_arrangement:'fold' as const,vth0Scale:1};
const options:AcgExperimentalOptions={available:true,reason:null,profile:'sky130-legacy',cellName:'sky130_inverter',heights:[7,9],nfetVth0Scales:[.95,1,1.05],researchNotice:'Fixture'};
const capabilities={cell_height_tracks:{available:true},vth0Scale:{available:true},pin_access_count:{available:false},pin_offset_phase:{available:false},tx_arrangement:{available:false}};
function view(status:AcgInteractionSubmissionView['status']='queued'):AcgInteractionSubmissionView{return {schemaVersion:'acg.interaction-submission.v1',id:'parent',scope:'cell-workflow-2x2',stage:'cell-workflows',status,fixed,automation:{configured:false,groupId:null},children:([['h7-v095',7,.95],['h7-v105',7,1.05],['h9-v095',9,.95],['h9-v105',9,1.05]] as const).map(([coordinate,cellHeightTracks,nfetVth0Scale],i)=>({coordinate,cellHeightTracks,nfetVth0Scale,workflowId:status==='partial'&&i>1?null:'child-'+i,automation:{phase:'cell-workflows',candidateId:null,qualificationId:null,repeatFirstRunId:null,repeatSecondRunId:null,issues:[]},status:status==='partial'&&i>1?'not-submitted':'queued'})),wholeIbex:{status:'pending',interaction:'pending',reproducibility:'pending'},issues:status==='partial'?[{code:'CHILD_RESERVATION_INCOMPLETE',message:'Two workflows remain unsubmitted.',retrySameRequest:true}]:[],qualified:false};}
const storage=()=>{const map=new Map<string,string>();return{getItem:(k:string)=>map.get(k)??null,setItem:(k:string,v:string)=>{map.set(k,v);}};};
afterEach(()=>{vi.unstubAllGlobals();setApiCsrfToken(null);});
describe('2×2 cell workflow UI',()=>{
 it('selects both libraries of each recorded repeat in run order',()=>{
  const child = view().children[0];
  expect(pairedRepeatResultIds(child)).toEqual([]);
  child.automation.repeatFirstRunId = 'first';
  expect(pairedRepeatResultIds(child)).toEqual(['paired:first:reference','paired:first:treatment']);
  child.automation.repeatSecondRunId = 'second';
  expect(pairedRepeatResultIds(child)).toEqual([
    'paired:first:reference','paired:first:treatment','paired:second:reference','paired:second:treatment'
  ]);
 });
 it('requires all four exact corners without changing the current cell/arrangement/pins',()=>{
  expect(cellMatrixAvailability(options,fixed.cellName,variables).available).toBe(true);
  expect(cellMatrixAvailability({...options,heights:[9]},fixed.cellName,variables)).toMatchObject({available:false,reason:expect.stringContaining('7T')});
  expect(cellMatrixAvailability({...options,nfetVth0Scales:[1.05]},fixed.cellName,variables).available).toBe(false);
  expect(cellMatrixAvailability(options,fixed.cellName,{...variables,pin_access_count:2}).available).toBe(false);
  const nand:AcgExperimentalOptions={...options,capabilities:[{cellName:'sky130_fd_sc_hd__nand2_2',heights:[9],arrangements:['interdigit']}]};
  expect(cellMatrixAvailability(nand,'sky130_fd_sc_hd__nand2_2',{...variables,tx_arrangement:'interdigit'}).available).toBe(false);
 });

 it('renders one existing-style action with all corners required and permanent warning',()=>{
  const props={available:true,capabilities,experimental:options,onSubmit:()=>{},onSubmitMatrix:()=>{}};
  const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,props));
  expect(html).toContain('Submit 7T/9T × 0.95/1.05 workflows');expect(html).toContain('Research only');
  const disabled=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{...props,experimental:{...options,heights:[9]}}));
  expect(disabled).toMatch(/disabled=""[^>]*>Submit 7T\/9T/);expect(disabled).toContain('7T');
 });
 it('coalesces requests and retains the exact key after network failure and owner reload',async()=>{
  const saved=storage(),send=vi.fn(async(_request:AcgInteractionSubmissionRequest)=>{throw Error('network');});
  const first=new CellMatrixSubmission('owner',saved,()=> 'stable_key_123456789');
  const one=first.submit(fixed,send),two=first.submit(fixed,send);expect(one).toBe(two);await expect(one).rejects.toThrow('network');expect(send).toHaveBeenCalledTimes(1);
  const recovered=new CellMatrixSubmission('owner',saved,()=> 'must_not_be_used_1234');
  const retry=vi.fn(async(_request:AcgInteractionSubmissionRequest)=>view());await recovered.submit(fixed,retry);
  expect(retry.mock.calls[0][0].idempotencyKey).toBe('stable_key_123456789');
  expect(send.mock.calls[0][0].idempotencyKey).toBe('stable_key_123456789');
  expect(recovered.remembered()).toEqual(['parent']);expect(new CellMatrixSubmission('other',saved).remembered()).toEqual([]);
 });
 it('resumes partial reservations only by explicit action and the same original key',async()=>{
  const saved=storage(),requests:AcgInteractionSubmissionRequest[]=[];
  const client=new CellMatrixSubmission('owner',saved,()=> 'partial_key_12345678');
  const partial=await client.submit(fixed,async r=>{requests.push(r);return view('partial');});
  const restored=new CellMatrixSubmission('owner',saved);expect(restored.canResume(partial)).toBe(true);expect(requests).toHaveLength(1);
  await restored.resume(partial,async r=>{requests.push(r);return view();});
  expect(requests[1]).toEqual(requests[0]);expect(restored.canResume(partial)).toBe(false);
  await expect(restored.resume(partial,async()=>view())).rejects.toThrow('original request key');
 });

 it('separates changed settings and rejects a response for another vector',async()=>{
  const client=new CellMatrixSubmission('owner',storage(),()=> 'key_for_settings_12345');
  await expect(client.submit({...fixed,pinAccessCount:2},async()=>view())).rejects.toThrow('settings differ');
  expect(client.remembered()).toEqual([]);
 });
 it('uses exact POST bodies and read-only GET with encoded identifiers',async()=>{
  const fetch=vi.fn(async()=>new Response(JSON.stringify({data:view()}),{status:200,headers:{'Content-Type':'application/json'}}));vi.stubGlobal('fetch',fetch);setApiCsrfToken('csrf');
  const request={...fixed,idempotencyKey:'request_key_12345678'};await submitCellInteractionSubmission(request);await readCellInteractionSubmission('parent/one');await cancelCellInteractionSubmission('parent/one');
  expect(fetch.mock.calls[0][0]).toContain('/acg-cellgen/interaction-workflows');
  const calls=fetch.mock.calls as unknown as [string,RequestInit][];
  expect(JSON.parse(String(calls[0][1].body))).toEqual(request);expect(calls[0][1].method).toBe('POST');expect(calls[1][0]).toContain('parent%2Fone');expect(calls[1][1].method??'GET').toBe('GET');expect(calls[2][1].body).toBe('{}');
 });
 it('shows four child statuses in the existing Results and truthful pending scope',()=>{
  const row=view('partial');const state:CellMatrixState={rows:[row],error:null,busy:false,submit:async()=>null,resume:async()=>null,cancel:async()=>null,canResume:()=>true};
  const html=renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state,onView:()=>{}}));
  expect(html).toContain('7T × 0.95');expect(html).toContain('9T × 1.05');expect(html).toContain('Resume missing workflows');expect(html).toContain('Two workflows remain unsubmitted.');expect(html).toContain('Select recorded workflows for comparison');expect(html).toContain('Whole-Ibex interaction');expect(html).not.toContain('<details open');
 });
 it('polls only active children and never treats completion as full-chip acceptance',()=>{
  expect(activeCellMatrix(view())).toBe(true);const partial=view('partial');partial.children.forEach(c=>{if(c.workflowId)c.status='awaiting-qualification';});expect(activeCellMatrix(partial)).toBe(false);
  expect(activeCellMatrix(view('awaiting-candidate-qualification'))).toBe(true);
  const failed=view('failed');failed.children.forEach(c=>{c.status='failed';c.automation.phase='failed';});expect(activeCellMatrix(failed)).toBe(false);
 });
});

describe('administrator full-flow group selection',()=>{
 it('defaults to the configured opaque group and labels cell-only fallback explicitly',()=>{
  const props={available:true,capabilities,experimental:options,onSubmit:()=>{},onSubmitMatrix:()=>{}};
  const configured=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{...props,interactionGroups:[{id:'admin-group',label:'Full paired workflow'}]}));
  const loading=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{...props,interactionGroupsLoading:true}));expect(loading).toContain('Loading administrator automation groups');expect(loading).toMatch(/disabled=""[^>]*>Submit 7T\/9T/);
  expect(configured).toContain('value="admin-group" selected=""');expect(configured).toContain('Full paired workflow');
  expect(renderToStaticMarkup(createElement(DtcoCellArchitectureInput,props))).toContain('full-flow configuration unavailable');
 });
 it('retains the exact automation group on network retry and partial recovery',async()=>{
  const saved=storage(),requests:AcgInteractionSubmissionRequest[]=[];
  const row={...view('partial'),automation:{configured:true,groupId:'opaque-admin'}};
  const client=new CellMatrixSubmission('owner',saved,()=> 'group_request_12345678');
  await client.submit({...fixed,groupId:'opaque-admin'},async r=>{requests.push(r);return row;});
  const restored=new CellMatrixSubmission('owner',saved);await restored.resume(row,async r=>{requests.push(r);return {...row,status:'queued'};});
  expect(requests[0]).toEqual({...fixed,groupId:'opaque-admin',idempotencyKey:'group_request_12345678'});expect(requests[1]).toEqual(requests[0]);
 });
});

it('keeps polling real downstream phases and exposes actionable handoff issues',()=>{
 const row=view('awaiting-candidate-qualification');row.automation={configured:true,groupId:'admin'};
 row.children[0].automation={phase:'qualification',candidateId:'candidate',qualificationId:'check',repeatFirstRunId:null,repeatSecondRunId:null,issues:[]};
 expect(activeCellMatrix(row)).toBe(true);
 row.children.forEach(child=>{child.status='awaiting-qualification';child.automation.phase='blocked';});
 row.children[0].automation={...row.children[0].automation,phase:'blocked',issues:[{code:'AUTOMATIC_HANDOFF_BLOCKED',message:'Characterization evidence is missing.'}]};
 expect(activeCellMatrix(row)).toBe(false);
 const state:CellMatrixState={rows:[row],busy:false,error:null,submit:async()=>null,resume:async()=>null,cancel:async()=>null,canResume:()=>false};
 const html=renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state,onView:()=>{}}));
 expect(html).not.toContain('Cancel 2×2 workflows');expect(html).toContain('Characterization evidence is missing.');expect(html).toContain('Waiting for required evidence');expect(html).toContain('Whole-Ibex interaction');
});

it('renders only an authenticated summary DTO as descriptive whole-Ibex contrasts',()=>{
 const row=view('completed');row.wholeIbex={status:'completed',interaction:'descriptive-available',reproducibility:'verified'};
 row.summary={schemaVersion:'acg.interaction-summary.v1',method:'descriptive-difference-in-differences',formula:'h9-v105 - h9-v095 - h7-v105 + h7-v095',scope:'four-actual-candidate-repeats',statisticalValidation:false,signoff:false,qualified:false,parentSnapshotSha256:'a'.repeat(64),sources:[],metrics:Object.fromEntries(['wnsNs','tnsNs','powerW','areaUm2','irDropV','minimumClockPeriodNs','fmaxMHz'].map(key=>[key,{unit:key==='powerW'?'W':key==='areaUm2'?'um2':key==='irDropV'?'V':key==='fmaxMHz'?'MHz':'ns',reference:-.1,treatment:.2}])) as NonNullable<AcgInteractionSubmissionView['summary']>['metrics']};
 const state:CellMatrixState={rows:[row],busy:false,error:null,submit:async()=>null,resume:async()=>null,cancel:async()=>null,canResume:()=>false};
 const html=renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state}));
 expect(html).toContain('Whole-Ibex descriptive interaction');expect(html).toContain('Reference interaction');expect(html).toContain('statistical validation, signoff and library qualification are not established');expect(html).toContain('>W</td>');expect(html).toContain('>-0.1</td>');expect(activeCellMatrix(row)).toBe(false);
});

// Server progress fixtures: these tests do not create workflows or qualify libraries.
const libraryFixture:AcgLibraryPreparationView={schemaVersion:'acg.library-preparation-view.v1',id:'library-fixture',status:'blocked',assembly:'pending',items:[{master:'INV_TEST',function:'inverter',status:'complete',issue:null,childWorkflowId:'library-child'},{master:'FF_TEST',function:'flip-flop',status:'unsupported',issue:'No supported generation source for requirement',childWorkflowId:null}]};
describe('library preparation in existing coordinate Results',()=>{
 it('is absent for legacy progress and defaults to collapsed, with actual missing-cell reasons',()=>{
  expect(renderToStaticMarkup(createElement(DtcoLibraryPreparationProgress,{}))).toBe('');
  const html=renderToStaticMarkup(createElement(DtcoLibraryPreparationProgress,{preparation:libraryFixture,onView:()=>{}}));
  expect(html).toContain('<details>');expect(html).not.toContain('<details open');
  expect(html).toContain('FF_TEST');expect(html).toContain('Unsupported cell');expect(html).toContain('No supported generation source for requirement');
  expect(html).toContain('View cell workflow');expect(html).not.toContain('Generate');expect(html).not.toContain('library-fixture');
  const constructed=renderToStaticMarkup(createElement(DtcoLibraryPreparationProgress,{preparation:{...libraryFixture,status:'constructed',assembly:'constructed'}}));
  expect(constructed).toContain('Assembled; qualification pending');expect(constructed).toContain('does not grant qualification or flow eligibility');
 });
 it('embeds optional progress in the coordinate row and refreshes existing workflow history',()=>{
  const row=view('awaiting-candidate-qualification');row.automation={configured:true,groupId:'group'};
  row.children.forEach(c=>{c.status='awaiting-qualification';c.automation.phase='blocked';});
  row.children[0].automation.phase='library-preparation';row.children[0].automation.libraryPreparation={...libraryFixture,status:'running'};
  expect(activeCellMatrix(row)).toBe(true);expect(cellMatrixResultIds([row])).toContain('library-child');
  const state={rows:[row],error:null,busy:false,canResume:()=>false,resume:vi.fn(),cancel:vi.fn(),submit:vi.fn()} as unknown as CellMatrixState;
  const html=renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state,onView:()=>{}}));
  expect(html).toContain('Preparing required library cells');expect(html).toContain('Research library');expect(html).toContain('No supported generation source');
  row.status='cancelled';expect(activeCellMatrix(row)).toBe(false);
 });
});

it('shows the optional public library preparation issue without opening details',()=>{
 const issue='Required library cells are not yet available for assembly.';
 const html=renderToStaticMarkup(createElement(DtcoLibraryPreparationProgress,{preparation:{...libraryFixture,issue}}));
 expect(html).toContain(issue);expect(html).toContain('jobs-notice--warning');expect(html).toContain('<details>');expect(html).not.toContain('<details open');
 const absent=renderToStaticMarkup(createElement(DtcoLibraryPreparationProgress,{preparation:{...libraryFixture,issue:null}}));
 expect(absent).not.toContain(issue);
});

it('treats a blocked parent as terminal while preserving recorded Results and collapsed reasons',()=>{
 const row=view('blocked');row.automation={configured:true,groupId:'group'};
 row.children.forEach(c=>{c.status='awaiting-qualification';c.automation.phase='complete';});
 row.children[0].automation.phase='blocked';row.children[0].automation.libraryPreparation=libraryFixture;
 expect(activeCellMatrix(row)).toBe(false);
 const state={rows:[row],error:null,busy:false,canResume:()=>false,resume:vi.fn(),cancel:vi.fn(),submit:vi.fn()} as unknown as CellMatrixState;
 const html=renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state,onView:()=>{}}));
 expect(html).toContain('Blocked; required evidence or configuration unavailable');expect(html).toContain('No supported generation source for requirement');
 expect(html).toContain('View cell workflow');expect(html).toContain('Select recorded workflows for comparison');
 expect(html).not.toContain('Cancel 2×2 workflows');expect(html).not.toContain('<details open');
});

it('continues polling and cancellation for failed or blocked parents with real running siblings',()=>{
 const row=view('failed');row.automation={configured:true,groupId:'group'};
 row.children.forEach(c=>{c.status='failed';c.automation.phase='failed';});
 row.children[1].status='running';expect(activeCellMatrix(row)).toBe(true);
 const state={rows:[row],error:null,busy:false,canResume:()=>false,resume:vi.fn(),cancel:vi.fn(),submit:vi.fn()} as unknown as CellMatrixState;
 expect(renderToStaticMarkup(createElement(DtcoCellMatrixProgress,{state}))).toContain('Cancel 2×2 workflows');
 row.children[1].workflowId=null;expect(activeCellMatrix(row)).toBe(false);
 row.status='blocked';row.children[1].automation.libraryPreparation={...libraryFixture,status:'failed',items:[{...libraryFixture.items[0],status:'running'}]};
 expect(activeCellMatrix(row)).toBe(true);
 row.children[1].automation.libraryPreparation.items[0].status='pending';expect(activeCellMatrix(row)).toBe(false);
 row.children[1].automation.libraryPreparation.status='blocked';expect(activeCellMatrix(row)).toBe(true);
 for(const status of ['completed','cancelled'] as const){row.status=status;expect(activeCellMatrix(row)).toBe(false);}
});
it('does not mistake recipe placeholders or completed phases for running work',()=>{
 const row=view('blocked');row.automation={configured:true,groupId:'group'};
 row.children.forEach(c=>{c.workflowId=null;c.status='queued';c.automation.phase='complete';});
 expect(activeCellMatrix(row)).toBe(false);
 row.children[0].automation.phase='blocked';expect(activeCellMatrix(row)).toBe(false);
 for(const phase of ['candidate','qualification','repeat'] as const){row.children[0].automation.phase=phase;expect(activeCellMatrix(row)).toBe(true);}
 row.children[0].automation.phase='cell-workflows';expect(activeCellMatrix(row)).toBe(false);
 for(const status of ['queued','running'] as const){row.status=status;expect(activeCellMatrix(row)).toBe(true);}
});

it('shows concrete default-control configuration gaps and blocks only the matrix action',()=>{
 const group={id:'group',label:'Full automation',readiness:{ready:false,issues:[{coordinate:'h7-v095',master:'FF_REQUIRED',code:'native-profile-missing',message:'The required cell has no administrator-configured native profile.'}]}};
 const props={available:true,capabilities,experimental:options,onSubmit:()=>{},onSubmitMatrix:()=>{},interactionGroups:[group]};
 expect(interactionGroupBlocked(group,variables)).toBe(true);
 const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,props));
 expect(html).toContain('Default-control configuration check');expect(html).toContain('7T × 0.95 · FF_REQUIRED');expect(html).toContain('no administrator-configured native profile');
 expect(html).toMatch(/<button[^>]*disabled=""[^>]*>Submit 7T\/9T/);
 expect(html).toMatch(/<button[^>]*>Submit experimental INV<\/button>/);expect(html).toContain('Research only');
});
it('keeps legacy groups compatible without presenting missing readiness as success',()=>{
 const group={id:'legacy',label:'Existing group'};
 expect(interactionGroupBlocked(group,variables)).toBe(false);
 const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,capabilities,experimental:options,onSubmit:()=>{},onSubmitMatrix:()=>{},interactionGroups:[group]}));
 expect(html).toContain('Configuration readiness is unknown');expect(html).not.toMatch(/<button[^>]*disabled=""[^>]*>Submit 7T\/9T/);
});
it('retains default-control issues while rechecking different configured controls on submit',()=>{
 const group={id:'group',label:'Full automation',readiness:{ready:false,issues:[{coordinate:'h9-v105',master:'INV_REQUIRED',code:'catalog-entry-unavailable',message:'Default-control catalog entry unavailable.'}]}};
 const changed={...variables,pin_access_count:2 as const,pin_offset_phase:1 as const};
 const configured:AcgExperimentalOptions={...options,capabilities:[{cellName:'sky130_inverter',heights:[7,9],arrangements:[],accessCombinations:[{height:7,values:[[1,0],[2,1]]},{height:9,values:[[1,0],[2,1]]}]}]};
 expect(interactionGroupBlocked(group,changed)).toBe(false);
 const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,capabilities,experimental:configured,initialValue:changed,onSubmit:()=>{},onSubmitMatrix:()=>{},interactionGroups:[group]}));
 expect(html).toContain('Readiness for the selected settings is unknown');expect(html).toContain('Default-control catalog entry unavailable.');expect(html).not.toMatch(/<button[^>]*disabled=""[^>]*>Submit 7T\/9T/);
});
it('does not poll fatal library placeholders but retains cancellation for real running children',()=>{
 const row=view('blocked');row.automation={configured:true,groupId:'group'};
 row.children.forEach(c=>{c.workflowId=null;c.status='queued';c.automation.phase='blocked';});
 row.children[0].automation.phase='library-preparation';row.children[0].automation.libraryPreparation={...libraryFixture,status:'blocked',issue:'Preparation configuration is invalid.',items:[{...libraryFixture.items[0],status:'pending'}]};
 expect(activeCellMatrix(row)).toBe(false);
 row.children[0].automation.libraryPreparation.items[0].status='running';expect(activeCellMatrix(row)).toBe(true);
});
