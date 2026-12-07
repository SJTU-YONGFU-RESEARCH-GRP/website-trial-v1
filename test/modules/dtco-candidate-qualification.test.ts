import {afterEach,describe,expect,it,vi} from 'vitest';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import type {AcgCandidateQualification} from '../../shared/contracts/acgCandidates';
import {candidateQualificationSummary,latestCandidateQualification,candidateQualificationCapabilities} from '../../src/pages/dtco/candidateQualification';
import {DtcoCandidateQualification} from '../../src/pages/dtco/DtcoCandidateQualification';
import {readCandidateQualifications,checkCandidateQualification,cancelCandidateQualification} from '../../src/api/cellArchitecture';
import {setApiCsrfToken} from '../../src/api/client';
const row=():AcgCandidateQualification=>({id:'q1',candidateId:'candidate',status:'checked',available:true,eligibleForFlow:false,checks:(['reference','treatment'] as const).flatMap(branch=>(Object.keys(candidateQualificationCapabilities) as Array<keyof typeof candidateQualificationCapabilities>).map(capability=>({branch,capability,status:'pass' as const,code:'PASS',action:'Evidence verified'}))),createdAt:'2026-11-19T01:00:00Z',updatedAt:'2026-11-19T01:01:00Z'});
const render=(value?:AcgCandidateQualification,readOnly=false)=>renderToStaticMarkup(createElement(DtcoCandidateQualification,{row:value,busy:false,readOnly,onCheck:vi.fn(),onCancel:vi.fn()}));
afterEach(()=>{vi.unstubAllGlobals();setApiCsrfToken(null);});
describe('candidate qualification UI/request fixtures (no native)',()=>{
 it('keeps constructed without checks distinct from passed qualification',()=>{expect(candidateQualificationSummary()).toBe('Qualification checks not recorded');expect(render()).toContain('Check qualification');});
 it('requires all eight distinct checks and available authority before a passed summary',()=>{const x=row();expect(candidateQualificationSummary(x)).toBe('Eight checks passed; production qualification pending');x.checks.pop();expect(candidateQualificationSummary(x)).toContain('Missing evidence');});
 it('rejects duplicated slots and unavailable authority as complete',()=>{const x=row();x.checks[7]=x.checks[0];expect(candidateQualificationSummary(x)).toContain('Missing evidence');const y=row();y.available=false;expect(candidateQualificationSummary(y)).toContain('Missing evidence');});
 it.each(['missing','unsupported','mismatch'] as const)('shows %s actionable evidence without claiming qualification',status=>{const x=row();x.available=false;x.checks[0]={...x.checks[0],status,action:'Provide current source-bound evidence'};const html=render(x);expect(html).toContain('Provide current source-bound evidence');expect(html).toContain(status==='unsupported'?'Unsupported':status==='mismatch'?'Evidence mismatch':'Missing evidence');expect(html).toContain('do not grant production qualification');});
 it('shows individual cell actions inside the collapsed qualification check',()=>{
  const candidate=row();
  candidate.checks[6]={...candidate.checks[6],status:'missing',action:'Combined action',
   cellActions:[{master:'LATCH',action:'Measure gate width.'},{master:'SET',action:'Register event power.'}]};
  const html=render(candidate);
  expect(html).toContain('<li><strong>LATCH</strong><small>Measure gate width.</small></li>');
  expect(html).toContain('<li><strong>SET</strong><small>Register event power.</small></li>');
  expect(html).not.toContain('Combined action');
 });
 it('counts each expected slot once and exports the displayed check',()=>{
  const candidate=row();
  candidate.checks[6]={...candidate.checks[6],status:'missing'};
  const html=render(candidate);
  expect(html).toContain('7/8 checks passed · Treatment · Measured characterization');
  const data=html.match(/href="data:application\/json;charset=utf-8,([^"]+)"/);
  expect(JSON.parse(decodeURIComponent(data![1]))).toEqual(candidate);
  candidate.checks.push(candidate.checks[0]);
  expect(render(candidate)).toContain('6/8 checks passed');
  candidate.status='checking';
  expect(render(candidate)).not.toContain('/8 checks passed');
 });
 it('shows checking and cancellation while disabling duplicate POST',()=>{const x=row();x.status='checking';const html=render(x);expect(html).toContain('Checking qualification evidence');expect(html).toContain('Cancel check');expect(html).toMatch(/disabled=""[^>]*>Recheck qualification/);});
 it.each(['queued','failed','cancelled'] as const)('renders %s lifecycle honestly',status=>{const x=row();x.status=status;expect(candidateQualificationSummary(x).toLowerCase()).toContain(status==='queued'?'queued':status);});
 it('shows eight labelled rows with collapsed details and suppresses read-only mutations',()=>{const html=render(row(),true);expect(html.match(/<tr>/g)).toHaveLength(9);expect(html).toContain('Placement site and power network');expect(html).not.toContain('<details open');expect(html).not.toContain('<button');});
 it('uses newest owner-scoped candidate result and rejects foreign candidate response',()=>{const older=row(),newer={...row(),id:'q2',createdAt:'2026-11-19T02:00:00Z'};expect(latestCandidateQualification([older,newer],'candidate')?.id).toBe('q2');expect(()=>latestCandidateQualification([newer],'foreign')).toThrow('does not match');});
 it('GET is read-only and POST only carries an idempotency key with CSRF',async()=>{const fetch=vi.fn(async()=>new Response(JSON.stringify({data:row()})));vi.stubGlobal('fetch',fetch);setApiCsrfToken('csrf');await readCandidateQualifications('a/b');await checkCandidateQualification('a/b','key');await cancelCandidateQualification('a/b','check/id');const calls=fetch.mock.calls as unknown as Array<[string,RequestInit]>;expect(calls.map(call=>call[0])).toEqual(['/api/acg-cellgen/candidates/a%2Fb/qualification','/api/acg-cellgen/candidates/a%2Fb/qualification','/api/acg-cellgen/candidates/a%2Fb/qualification/check%2Fid/cancel']);expect(calls[0][1].method).toBe('GET');expect(calls[0][1].body).toBeUndefined();expect(calls[1][1].method).toBe('POST');expect(JSON.parse(calls[1][1].body as string)).toEqual({idempotencyKey:'key'});expect(new Headers(calls[1][1].headers).get('X-CSRF-Token')).toBe('csrf');expect(calls[2][1].body).toBeUndefined();});
});
