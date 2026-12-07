/** Synthetic test-only receipt graph; never native integration evidence. */
import fs from 'node:fs/promises';
import path from 'node:path';
import { createHash } from 'node:crypto';
export async function diagnosticFixture(root:string,owner:string) {
  const files:Record<string,any> = {}, ports=['D0','GATE_N0','Q0','D1','GATE_N1','Q1','VDD','VSS'], pairs=ports.map(p=>[p,p,'Match']);
  const put=async(role:string,value:any) => {
    const bytes=Buffer.isBuffer(value)?value:Buffer.from(typeof value==='string'?value:JSON.stringify(value));
    const filename=path.join(root,role);await fs.writeFile(filename,bytes);
    return files[role]={path:filename,sha256:createHash('sha256').update(bytes).digest('hex'),sizeBytes:bytes.length};
  };
  await put('gds',Buffer.from('synthetic-gds-test-only'));await put('source-reference','synthetic source reference');await put('lvs-database','synthetic lvsdb');
  for(const role of ['sky130A_mr','sky130A_feol']) await put(role,'<report-database><items></items></report-database>');
  const flags={eligibleForPlacement:false,eligibleForFlow:false,admittedSymmetryX:false};
  await put('merge-audit',{schema:'research.latch.actual-six-route-merge.v1',status:'GEOMETRY_READY_FOR_INDEPENDENT_PV',...flags,candidate:files.gds,sourceGeometryPreserved:true,odbDefPerNetGeometryUnionsExact:true,allActualSignalWireViaAndBTermUnionsIncluded:true,signalConnectivity:Object.fromEntries(ports.slice(0,6).map(p=>[p,{externalTerminalReached:true,distinctFromOtherSignalAndPGComponents:true}]))});
  await put('route-receipt',{schema:'research.latch.six-signal-route.attempt.v1',status:'SIX_SIGNAL_ROUTE_GEOMETRY_READY_FOR_INDEPENDENT_PV',...flags,candidate:files.gds,mergeAudit:files['merge-audit']});
  const named={pass:true,expected:ports,missing:[],extra:[],disconnected:[]}, bindings={pass:true,pairs,mismatches:[]};
  const decks=['sky130A_mr','sky130A_feol'].map((id,i)=>({id,status:'PASS',marker_count:0,report_sha256:files[id].sha256,deck_sha256:['6cbb73fc445eae75e7827a7eaa94d79dd107205dbef28b01c9a15685746919e2','efa5c6c99d43d7311219f4ca62e8ae27d726f816aa967941eac5dffe4d0b7f30'][i]}));
  await put('pv-summary',{pdk:'sky130',layout_topcell:'research_latch_r0_mx_pair',gds_hash:'sha256:'+files.gds.sha256,source_netlist_hash:'sha256:'+files['source-reference'].sha256,pass:true,overall_status:'PASS',drc:{pass:true,marker_count:0,gds_sha256:files.gds.sha256,decks},lvs:{pass:true,status:'PASS',exit_code:0,gds_sha256:files.gds.sha256,reference_sha256:files['source-reference'].sha256,named_ports:named,pin_bindings:bindings,deck_sha256:'c872c2d0a0cdc2993be85ce71b152d05b2c37140dde9b436500e1abd23b7d7aa'}});
  await put('pv-receipt',{schema:'research.latch.six-signal-route.pv-receipt.v1',status:'SCOPED_ROUTED_PAIR_PV_PASS_PENDING_INDEPENDENT_XREF_REVIEW',...flags,candidate:files.gds,sourceReference:files['source-reference'],refs:[files['pv-summary']]});
  await put('independent-review',{schemaVersion:'research.latch-six-route-independent-xref.v1',status:'PASS',devicePairCount:36,exactPinPairs:pairs,refs:['pv-receipt','lvs-database','sky130A_mr','sky130A_feol'].map(r=>files[r])});
  const entry={id:'synthetic-test-only',title:'Synthetic test-only physical evidence',allowedOwnerIds:[owner],files};
  const save=async()=>{const file=await put('catalog',{schema:'acg.research-diagnostic.catalog.v1',entries:[{...entry,files:Object.fromEntries(Object.entries(files).filter(([k])=>k!=='catalog'))}]});return file;};
  return {entry,save};
}
