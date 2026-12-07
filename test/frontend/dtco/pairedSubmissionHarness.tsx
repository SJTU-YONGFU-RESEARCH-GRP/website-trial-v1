// Test-only browser hook harness; intercepted readiness is not native qualification.
import {createElement as h,useState} from 'react';
import {createRoot} from 'react-dom/client';
import {useDtcoPairedIbex} from '../../../src/pages/dtco/useDtcoPairedIbex';
import {setApiCsrfToken} from '../../../src/api/client';
export function mount(host:HTMLElement){
 setApiCsrfToken('test-only-csrf');
 function Harness(){const [owner,setOwner]=useState('a'),[changed,setChanged]=useState(0),[submitted,setSubmitted]=useState<string|null>(null);const state=useDtcoPairedIbex(owner,()=>setChanged(x=>x+1));return h('section',{'aria-label':'Paired lifecycle test'},
 h('button',{onClick:()=>setOwner('b')},'Switch owner'),h('button',{onClick:state.refresh},'Refresh'),h('button',{onClick:()=>{void state.submit().then(setSubmitted);}},'Submit'),h('button',{onClick:()=>{void state.cancel('run-test');}},'Cancel'),
 h('pre',null,JSON.stringify({owner,options:state.options,busy:state.busy,loading:state.loading,error:state.error,changed,submitted})));}
 const root=createRoot(host);root.render(h(Harness));return()=>root.unmount();
}
