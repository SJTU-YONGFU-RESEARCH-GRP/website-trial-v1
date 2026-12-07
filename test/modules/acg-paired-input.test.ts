import {describe,it,expect} from 'vitest';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {DtcoPairedIbexInput} from '../../src/pages/dtco/DtcoPairedIbexInput';
import {pairedAvailabilityReason} from '../../src/pages/dtco/pairedAvailability';
import {PairedSubmission} from '../../src/pages/dtco/pairedSubmission';
const hash='a'.repeat(64);
describe('paired request controls',()=>{
 it('renders unavailable, loading/error and ready without inferred results',()=>{
 const props={options:{available:false,reasons:['Physical closure unavailable'],planSha256:hash,scopeNotice:'Research only'},loading:false,busy:false,error:null,authenticated:true,readOnly:false,onSubmit(){},onRefresh(){}};
 const unavailable=renderToStaticMarkup(createElement(DtcoPairedIbexInput,props));expect(unavailable).toContain('Physical closure unavailable');expect(unavailable).toContain('disabled=""');expect(unavailable).toContain('<details>');expect(unavailable).not.toContain('<details open');
 const ready=renderToStaticMarkup(createElement(DtcoPairedIbexInput,{...props,options:{...props.options,available:true,reasons:[]}}));expect(ready).not.toContain('disabled=""');expect(ready).not.toContain('PPA:');
 expect(renderToStaticMarkup(createElement(DtcoPairedIbexInput,{...props,loading:true,error:'Request failed'}))).toContain('Loading paired availability');expect(renderToStaticMarkup(createElement(DtcoPairedIbexInput,{...props,authenticated:false}))).toContain('Sign in with ACG and DTCO access');
 });
 it('explains admission checks without exposing raw technical reasons in the visible warning',()=>{
 const raw='treatment/geometryPhysical: unsupported — No reviewed artifact proof parser for geometryPhysical';
 expect(pairedAvailabilityReason(raw)).toBe('Research library: verification of cell geometry, placement and pin access is not yet available.');
 expect(pairedAvailabilityReason('reference/selectedInterface: mismatch — exact selected master interface closure differs')).toContain('Reference library: evidence for required cells, ports and support cells does not match');
 expect(pairedAvailabilityReason('treatment/measuredCharacterization: missing — candidate-bound evidence absent')).toContain('evidence for measured timing and power is missing');
 expect(pairedAvailabilityReason('treatment/sitePdn: unsupported — parser missing')).toContain('placement rows and power connections');
 expect(pairedAvailabilityReason('unknown/schema: /private/path')).not.toContain('/private/path');
 const html=renderToStaticMarkup(createElement(DtcoPairedIbexInput,{options:{available:false,reasons:[raw],planSha256:hash,scopeNotice:'Research only'},loading:false,busy:false,error:null,authenticated:true,readOnly:false,onSubmit(){},onRefresh(){}}));
 const details=html.match(/<details>.*?<\/details>/)?.[0]??'';expect(details).toContain(raw);expect(details).toContain(hash);expect(details).not.toContain('open=');const visible=html.replace(details,'');expect(visible).toContain('Research library: verification of cell geometry');expect(visible).not.toContain('geometryPhysical');expect(visible).not.toContain('parser');expect(visible).not.toContain(hash);
 });
 it('persists unresolved keys per owner and plan; validates responses before clearing',async()=>{
 const entries=new Map<string,string>(),storage={getItem:(k:string)=>entries.get(k)??null,setItem:(k:string,v:string)=>{entries.set(k,v);},removeItem:(k:string)=>{entries.delete(k);}};const sent:{idempotencyKey:string;planSha256:string}[]=[];
 const send=async(request:typeof sent[number])=>{sent.push(request);throw new Error('network');};await expect(new PairedSubmission('a',send,storage).submit(hash)).rejects.toThrow('network');await expect(new PairedSubmission('a',send,storage).submit(hash)).rejects.toThrow('network');expect(sent[0]).toEqual(sent[1]);await expect(new PairedSubmission('b',send,storage).submit(hash)).rejects.toThrow();expect(sent[2].idempotencyKey).not.toBe(sent[0].idempotencyKey);
 const wrong=new PairedSubmission('a',async()=>({id:'bad',status:'queued',planSha256:'b'.repeat(64)}),storage);await expect(wrong.submit(hash)).rejects.toThrow('does not match');expect(entries.has('dtco-paired-unresolved:a')).toBe(true);
 const accepted=new PairedSubmission('a',async request=>({id:'ok',status:'queued',planSha256:request.planSha256}),storage);await expect(accepted.submit(hash)).resolves.toMatchObject({id:'ok'});expect(entries.has('dtco-paired-unresolved:a')).toBe(false);
 });
});
