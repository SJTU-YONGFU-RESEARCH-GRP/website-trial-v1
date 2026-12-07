import {afterEach, expect, it, vi} from 'vitest';
import {createElement} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {refreshLayoutCatalog, refreshPairedHistory, readPairedHistory, pairedHistoryUnavailable} from '../../src/pages/dtco/useDtcoCellArchitecture';
import {pollCellWorkflows, CellArchitectureOwnerFence} from '../../src/pages/dtco/cellArchitectureRequests';
import {DtcoResults} from '../../src/pages/dtco/DtcoResults';
import type {AcgPairedReadRun} from '../../shared/contracts/acgPairedIbex';
vi.mock('../../src/hooks/usePlotlyChart', () => ({usePlotlyChart: () => ({current: null})}));
afterEach(() => {vi.unstubAllGlobals();vi.useRealTimers();});
const oldRows = [{id:'retained-owner-run',status:'running'}] as AcgPairedReadRun[];
it('retains prior results on real API failure and clears the inline error after a successful refresh', async () => {
 const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({error:{code:'UNAVAILABLE',message:'History service unavailable'}}),{status:503})).mockResolvedValueOnce(new Response(JSON.stringify({data:[]})));
 vi.stubGlobal('fetch',fetch);
 let rows=oldRows,error:string|null=null;const accept=vi.fn((value:AcgPairedReadRun[])=>{rows=value;});
 await refreshPairedHistory(new AbortController().signal,()=>true,accept,value=>{error=value;});
 expect(error).toBe(pairedHistoryUnavailable);expect(rows).toBe(oldRows);expect(accept).not.toHaveBeenCalled();
 await refreshPairedHistory(new AbortController().signal,()=>true,accept,value=>{error=value;});
 expect(error).toBeNull();expect(rows).toEqual([]);
});
it('does not clear owner history for malformed responses',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({data:{unexpected:true}}))));const accept=vi.fn(),report=vi.fn();
 await refreshPairedHistory(new AbortController().signal,()=>true,accept,report);
 expect(accept).not.toHaveBeenCalled();expect(report).toHaveBeenCalledExactlyOnceWith(pairedHistoryUnavailable);
});
it.each(['owner-switch','abort'])('drops stale success and failure after %s',async kind=>{
 for(const status of [200,503]){
  let resolve!:(value:Response)=>void;vi.stubGlobal('fetch',vi.fn(()=>new Promise<Response>(done=>{resolve=done;})));
  const fence=new CellArchitectureOwnerFence('alice'),generation=fence.select('alice'),controller=new AbortController(),accept=vi.fn(),report=vi.fn();
  const pending=refreshPairedHistory(controller.signal,()=>fence.current(generation),accept,report);
  if(kind==='owner-switch')fence.select('bob');else controller.abort();
  resolve(new Response(JSON.stringify(status===200?{data:oldRows}:{error:{message:'Old owner error'}}),{status}));await pending;
  expect(accept).not.toHaveBeenCalled();expect(report).not.toHaveBeenCalled();
 }
});
it('polling retries a failure while retaining results and clears its error on the next read',async()=>{
 vi.useFakeTimers();let rows=oldRows,error:string|null=null;
 const stop=pollCellWorkflows({read:vi.fn().mockRejectedValueOnce(new Error('Temporary polling failure')).mockResolvedValueOnce([]),accept:(value:AcgPairedReadRun[])=>{rows=value;error=null;},reject:reason=>{error=(reason as Error).message;},active:value=>value.some(row=>row.status==='running'),current:()=>true,delayMs:10});
 await vi.advanceTimersByTimeAsync(10);expect(error).toBe('Temporary polling failure');expect(rows).toBe(oldRows);
 await vi.advanceTimersByTimeAsync(10);expect(error).toBeNull();expect(rows).toEqual([]);stop();
});
it('renders an inline unavailable status and retains selectable recorded rows without implying fresh data',()=>{
 const run={id:'retained-owner-run',status:'running',planSha256:'a'.repeat(64),branches:[{kind:'reference',status:'running',result:null},{kind:'treatment',status:'pending',result:null}]} as AcgPairedReadRun;
 const html=renderToStaticMarkup(createElement(DtcoResults,{rows:[],selectedIds:['paired:retained-owner-run:reference'],onSelect(){},active:false,pairedRuns:[run],pairedReadError:'History service unavailable'}));
 expect(html).toContain('role="alert">Paired history could not be refreshed: History service unavailable');expect(html).toContain('may be out of date');expect(html).toContain('Use Refresh Results to retry');expect(html).toContain('Selected result comparison');expect(html).toContain('no verified paired native result');
 const healthy=renderToStaticMarkup(createElement(DtcoResults,{rows:[],selectedIds:[],onSelect(){},active:false}));expect(healthy).not.toContain('Paired history could not be refreshed');
});

it('rejects malformed real polling data before replacing rows and never exposes raw API payloads',async()=>{
 vi.useFakeTimers();let rows=oldRows,error:string|null=null;
 vi.stubGlobal('fetch',vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({data:{unexpected:true}}))).mockResolvedValueOnce(new Response(JSON.stringify({error:{message:'secret-token /private/host/path'}}),{status:503})).mockResolvedValueOnce(new Response(JSON.stringify({data:[]}))));
 const stop=pollCellWorkflows({read:readPairedHistory,accept:value=>{rows=value;error=null;},reject:()=>{error=pairedHistoryUnavailable;},active:value=>value.some(row=>row.status==='running'),current:()=>true,delayMs:10});
 await vi.advanceTimersByTimeAsync(10);expect(rows).toBe(oldRows);expect(error).toBe(pairedHistoryUnavailable);
 await vi.advanceTimersByTimeAsync(10);expect(rows).toBe(oldRows);expect(error).not.toContain('secret-token');expect(error).not.toContain('/private');
 await vi.advanceTimersByTimeAsync(10);expect(rows).toEqual([]);expect(error).toBeNull();stop();
});
it('uses a fixed public message for initial API failures carrying private details',async()=>{
 vi.stubGlobal('fetch',vi.fn(async()=>new Response(JSON.stringify({error:{message:'secret-token /private/host/path'}}),{status:503})));
 const accept=vi.fn(),report=vi.fn();await refreshPairedHistory(new AbortController().signal,()=>true,accept,report);
 expect(accept).not.toHaveBeenCalled();expect(report).toHaveBeenCalledExactlyOnceWith(pairedHistoryUnavailable);
});

it('distinguishes a failed layout catalog from an empty catalog and ignores stale failures', async () => {
  const accept = vi.fn();
  const report = vi.fn();
  const signal = new AbortController().signal;
  const read = vi.fn().mockRejectedValueOnce(new Error('Catalog unavailable'))
    .mockResolvedValueOnce({ data: [] }).mockRejectedValueOnce(new Error('Previous owner'));
  await refreshLayoutCatalog(read, signal, () => true, accept, report);
  expect(report).toHaveBeenLastCalledWith('Catalog unavailable');
  await refreshLayoutCatalog(read, signal, () => true, accept, report);
  expect(accept).toHaveBeenLastCalledWith([]);
  expect(report).toHaveBeenLastCalledWith(null);
  await refreshLayoutCatalog(read, signal, () => false, accept, report);
  expect(report).toHaveBeenCalledTimes(2);
  expect(accept).toHaveBeenCalledTimes(2);
});
