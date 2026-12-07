import {experimentalCells,experimentalAccess,experimentalDraft,normalizeExperimentalCell,validExperimentalOptions} from '../../src/pages/dtco/experimentalCellOptions';
import {submitExperimentalCellWorkflow} from '../../src/api/cellArchitecture';
import {setApiCsrfToken} from '../../src/api/client';
import { afterEach, describe, expect, it, vi } from 'vitest';import { createElement } from 'react';import { renderToStaticMarkup } from 'react-dom/server';
import { ExperimentalSubmission } from '../../src/pages/dtco/experimentalSubmission';import { DtcoCellArchitectureInput } from '../../src/pages/dtco/DtcoCellArchitectureInput';
import type { AcgExperimentalOptions, AcgExperimentalSubmission } from '../../shared/contracts/acgCellgen';
// Synthetic frontend-only fixtures; no native acceptance is asserted.
const catalog:AcgExperimentalOptions={available:true,reason:null,profile:'sky130-legacy',cellName:'sky130_inverter',heights:[7,9],nfetVth0Scales:[.95,1,1.05],researchNotice:'Test-only research catalog'};
const capabilities={cell_height_tracks:{available:true},vth0Scale:{available:true},pin_access_count:{available:false},pin_offset_phase:{available:false},tx_arrangement:{available:false}};
afterEach(()=>{vi.unstubAllGlobals();setApiCsrfToken(null);});
describe('experimental single-cell submission',()=>{
 it('limits the rendered UI to catalog heights/discrete NMOS scaling and keeps other knobs unavailable',()=>{const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,experimental:catalog,capabilities,onSubmit(){}}));expect(html).toContain('NMOS nominal vth0 scale');expect(html).toContain('0.95 · 1.00 · 1.05');expect(html).toContain('type="range"');expect(html).toContain('step="1"');expect(html).toContain('Single-cell research only');expect(html).toContain('PMOS model remains');expect(html).toContain('aria-label="Pin access / phase" disabled=""');expect(html).toContain('Submit experimental INV');});
 it('retains intermediate model scales when advertised by the server',()=>{
   const options={...catalog,continuousNfetVth0:true};
   for (const scale of [0.99101,0.99102]) {
     const value={cell_height_tracks:7 as const,pin_access_count:1 as const,pin_offset_phase:0 as const,tx_arrangement:'fold' as const,vth0Scale:scale};
     const normalized=normalizeExperimentalCell(options,'sky130_inverter',value);
     expect(experimentalDraft(options,normalized.cellName,normalized.variables)?.nfetVth0Scale).toBe(scale);
     expect(experimentalDraft(options,normalized.cellName,{...value,vth0Scale:1.05001})).toBeNull();
     const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,experimental:options,capabilities,initialValue:value,onSubmit(){}}));
     expect(html).toContain(`value="${scale}"`);
     expect(html).toContain('step="0.00001"');
     expect(html).not.toContain('type="submit" disabled');
   }
 });
 it('disables submission during pending requests and when catalog is absent',()=>{for(const props of [{available:false},{available:true,busy:true}]){const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{...props,experimental:catalog,capabilities,onSubmit(){}}));expect(html).toContain('type="submit" disabled=""');}});
 it('coalesces pending sends and reuses an unresolved key after network failure and refresh, scoped by owner',async()=>{const values=new Map<string,string>(),storage={getItem:(k:string)=>values.get(k)??null,setItem:(k:string,v:string)=>{values.set(k,v)},removeItem:(k:string)=>{values.delete(k)}};const received:AcgExperimentalSubmission[]=[];let reject!:(e:Error)=>void;const send=vi.fn((request:AcgExperimentalSubmission)=>{received.push(request);return new Promise<never>((_,fail)=>{reject=fail})});const first=new ExperimentalSubmission('owner-a',send,storage),draft={cellHeightTracks:9 as const,nfetVth0Scale:.99101 as const};const p=first.submit(draft);expect(first.submit(draft)).toBe(p);await Promise.resolve();expect(send).toHaveBeenCalledTimes(1);reject(Error('network interrupted'));await expect(p).rejects.toThrow('network interrupted');const retrySend=vi.fn(async(request:AcgExperimentalSubmission)=>{received.push(request);return{id:'actual-server-id',status:'queued' as const}});const refreshed=new ExperimentalSubmission('owner-a',retrySend,storage);await refreshed.submit(draft);expect(received[1].idempotencyKey).toBe(received[0].idempotencyKey);expect(values.size).toBe(0);await new ExperimentalSubmission('owner-b',retrySend,storage).submit(draft);expect(received[2].idempotencyKey).not.toBe(received[0].idempotencyKey);expect(Object.keys(received[1]).sort()).toEqual(['cellHeightTracks','idempotencyKey','nfetVth0Scale']);});
 it('binds browser submissions and saved retry keys to the selected catalog version',async()=>{
   const oldVersion='a'.repeat(64),newVersion='b'.repeat(64);
   expect(validExperimentalOptions({...catalog,catalogSha256:'bad'})).toBe(false);
   const data=new Map<string,string>();
   const storage={getItem:(k:string)=>data.get(k)??null,setItem:(k:string,v:string)=>{data.set(k,v)},removeItem:(k:string)=>{data.delete(k)}};
   const fetch=vi.fn().mockRejectedValue(new Error('network'));
   vi.stubGlobal('fetch',fetch);
   for(const version of [oldVersion,oldVersion,newVersion]){
     const client=new ExperimentalSubmission('owner',async body=>(await submitExperimentalCellWorkflow(body,version)).data,storage,version);
     await expect(client.submit({cellHeightTracks:9,nfetVth0Scale:1})).rejects.toThrow('network');
   }
   const requests=fetch.mock.calls.map(([,init])=>({headers:new Headers(init.headers),body:JSON.parse(init.body)}));
   expect(requests.map(r=>r.headers.get('If-Match'))).toEqual([oldVersion,oldVersion,newVersion].map(v=>'"'+v+'"'));
   expect(requests[1].body.idempotencyKey).toBe(requests[0].body.idempotencyKey);
   expect(requests[2].body.idempotencyKey).not.toBe(requests[0].body.idempotencyKey);
   expect(requests[2].body).not.toHaveProperty('catalogSha256');
 });
 it('uses only server-listed cells and arrangements, with legacy catalog INV fallback',()=>{
 expect(experimentalCells(catalog).map(c=>c.cellName)).toEqual(['sky130_inverter']);
 const options={...catalog,capabilities:[{cellName:'sky130_inverter' as const,heights:[7 as const,9 as const],arrangements:[]},{cellName:'sky130_fd_sc_hd__nand2_2' as const,heights:[9 as const],arrangements:['fold' as const,'interdigit' as const]}]};
 expect(validExperimentalOptions(options)).toBe(true);
 const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,experimental:options,capabilities,initialCellName:'sky130_fd_sc_hd__nand2_2',onSubmit(){}}));
 expect(html).toContain('NAND2_2');expect(html).toContain('Submit experimental NAND2_2');expect(html).toContain('<option value="interdigit">');expect(html).not.toContain('<option value="7">');expect(html).toContain('administrator-configured joint combinations');expect(html).toContain('does not establish measured qualification');
 const variables={cell_height_tracks:7 as const,pin_access_count:1 as const,pin_offset_phase:0 as const,tx_arrangement:'interdigit' as const,vth0Scale:1};
 const nand=normalizeExperimentalCell(options,'sky130_fd_sc_hd__nand2_2',variables);expect(nand.variables.cell_height_tracks).toBe(9);expect(nand.variables.tx_arrangement).toBe('interdigit');
 const inv=normalizeExperimentalCell(options,'sky130_inverter',nand.variables);expect(inv.variables.tx_arrangement).toBe('fold');
 expect(experimentalDraft(options,'sky130_fd_sc_hd__nand2_2',variables)).toBeNull();
 expect(experimentalDraft(options,'sky130_inverter',variables)).toBeNull();
 expect(experimentalDraft(options,'sky130_fd_sc_hd__nand2_2',{...nand.variables,vth0Scale:1.01})).toBeNull();
 expect(experimentalDraft(options,'sky130_fd_sc_hd__nand2_2',{...nand.variables,pin_access_count:2})).toBeNull();
 expect(validExperimentalOptions({...options,capabilities:[{cellName:'sky130_fd_sc_hd__nand2_2',heights:[7],arrangements:['fold']}]})).toBe(false);
 });
 it('carries the chosen cell, legal height, arrangement and discrete model scale into the actual HTTP request',async()=>{
 const options={...catalog,capabilities:[{cellName:'sky130_fd_sc_hd__nand2_2' as const,heights:[9 as const],arrangements:['fold' as const,'interdigit' as const]}]};
 const draft=experimentalDraft(options,'sky130_fd_sc_hd__nand2_2',{cell_height_tracks:9,pin_access_count:1,pin_offset_phase:0,tx_arrangement:'interdigit',vth0Scale:1.05})!;
 const fetch=vi.fn(async()=>new Response(JSON.stringify({data:{id:'workflow',status:'queued'}})));vi.stubGlobal('fetch',fetch);setApiCsrfToken('fixture-csrf');
 const submission=new ExperimentalSubmission('owner',async request=>(await submitExperimentalCellWorkflow(request)).data);
 await submission.submit(draft);
 const [url,init]=fetch.mock.calls[0] as unknown as [string,RequestInit];expect(url).toBe('/api/acg-cellgen/experimental-workflows');expect(JSON.parse(String(init.body))).toMatchObject({cellName:'sky130_fd_sc_hd__nand2_2',cellHeightTracks:9,txArrangement:'interdigit',nfetVth0Scale:1.05});expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('fixture-csrf');
 });
 it('does not reuse a previous unresolved key for another cell or arrangement',async()=>{
 const send=vi.fn().mockRejectedValueOnce(Error('network')).mockResolvedValue({id:'new',status:'queued'});const submission=new ExperimentalSubmission('owner',send);
 await expect(submission.submit({cellHeightTracks:9,nfetVth0Scale:1})).rejects.toThrow('network');
 await submission.submit({cellName:'sky130_fd_sc_hd__nand2_2',txArrangement:'interdigit',cellHeightTracks:9,nfetVth0Scale:1});
 expect(send.mock.calls[0][0].idempotencyKey).not.toBe(send.mock.calls[1][0].idempotencyKey);
 });

 it('renders and submits only configured joint 9T tuples, keeping 7T fixed and resetting invalid switches',()=>{
 const options:AcgExperimentalOptions={...catalog,capabilities:[{cellName:'sky130_inverter',heights:[7,9],arrangements:[],accessCombinations:[{height:7,values:[[1,0]]},{height:9,values:[[1,0],[2,0],[1,1]]}]},{cellName:'sky130_fd_sc_hd__nand2_2',heights:[9],arrangements:['fold','interdigit']}]};
 const variables={cell_height_tracks:9 as const,pin_access_count:2 as const,pin_offset_phase:0 as const,tx_arrangement:'fold' as const,vth0Scale:1};
 expect(validExperimentalOptions(options)).toBe(true);
 expect(experimentalAccess(options,'sky130_inverter',9)).toEqual([[1,0],[2,0],[1,1]]);
 const html=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,experimental:options,capabilities,initialValue:variables,onSubmit(){}}));
 expect(html).toContain('aria-label="Pin access / phase"');expect(html).not.toContain('aria-label="Pin access / phase" disabled');expect(html).toContain('value="2:0" selected');expect(html).not.toContain('value="2:1"');
 expect(experimentalDraft(options,'sky130_inverter',variables)).toEqual({cellName:'sky130_inverter',txArrangement:'fold',cellHeightTracks:9,nfetVth0Scale:1,pinAccessCount:2,pinOffsetPhase:0});
 expect(experimentalDraft(options,'sky130_inverter',{...variables,pin_offset_phase:1})).toBeNull();
 const seven=normalizeExperimentalCell(options,'sky130_inverter',{...variables,cell_height_tracks:7});expect(seven.variables.pin_access_count).toBe(1);expect(seven.variables.pin_offset_phase).toBe(0);
 const nand=normalizeExperimentalCell(options,'sky130_fd_sc_hd__nand2_2',variables);expect(nand.variables.pin_access_count).toBe(1);expect(nand.variables.pin_offset_phase).toBe(0);
 const fixed=renderToStaticMarkup(createElement(DtcoCellArchitectureInput,{available:true,experimental:options,capabilities,initialValue:seven.variables,onSubmit(){}}));expect(fixed).toContain('aria-label="Pin access / phase" disabled');
 expect(validExperimentalOptions({...options,capabilities:[{...options.capabilities![0],accessCombinations:[{height:9,values:[[2,2 as 0]]}]}]})).toBe(false);
 });
 it('keeps full pin fields across network retry and refresh; a changed joint tuple gets a new key',async()=>{
 const values=new Map<string,string>(),storage={getItem:(k:string)=>values.get(k)??null,setItem:(k:string,v:string)=>{values.set(k,v)},removeItem:(k:string)=>{values.delete(k)}};
 const draft={cellName:'sky130_inverter' as const,txArrangement:'fold' as const,cellHeightTracks:9 as const,nfetVth0Scale:1 as const,pinAccessCount:2 as const,pinOffsetPhase:0 as const};
 const send=vi.fn().mockRejectedValue(Error('network'));await expect(new ExperimentalSubmission('owner',send,storage).submit(draft)).rejects.toThrow('network');
 await expect(new ExperimentalSubmission('owner',send,storage).submit(draft)).rejects.toThrow('network');expect(send.mock.calls[1][0]).toEqual(send.mock.calls[0][0]);
 const client=new ExperimentalSubmission('owner',send,storage);await expect(client.submit({...draft,pinAccessCount:1,pinOffsetPhase:1})).rejects.toThrow('network');expect(send.mock.calls[2][0].idempotencyKey).not.toBe(send.mock.calls[0][0].idempotencyKey);
 const fetch=vi.fn(async()=>new Response(JSON.stringify({data:{id:'workflow',status:'queued'}})));vi.stubGlobal('fetch',fetch);
 await new ExperimentalSubmission('owner',async request=>(await submitExperimentalCellWorkflow(request)).data,storage).submit({...draft,pinAccessCount:1,pinOffsetPhase:1});
 expect(JSON.parse(String((fetch.mock.calls[0] as unknown as [string,RequestInit])[1].body))).toMatchObject({cellName:'sky130_inverter',txArrangement:'fold',pinAccessCount:1,pinOffsetPhase:1});
 });

});
