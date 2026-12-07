"""Actual exported-GDS-bound native post-fill geometry audit, diagnostic only.

The routed-ODB replay chain and all physical qualification gates remain outside
this function. A caller-provided GDS-closure boolean is never accepted.
"""
from paired_split_pdn_handoff_v1 import checked, validate_actual_gds_closure
from postfill_master_inventory_v3 import final_native_inventory
from paired_physical_flow_v1 import _collect_final, _require_pg_graph
from pdn_landing_pg_graph_v2 import check
from pdn_landing_typed_pg_v2 import graph_shapes
from pdn_landing_stage_policy_v4 import screen_stripes
from pdn_landing_generation_stage_v1 import SPACING
from postfill_merge_provenance_v5 import verify as verify_merge

def audit_block(block,odb,final_odb,merge_request,merge_result,merge_invocation,merge_process,manifest,support_report,authenticated_physical_masters):
 checked(final_odb)
 m=verify_merge(merge_request,merge_result,merge_invocation,merge_process)
 if m['inputOdb']!=final_odb:raise ValueError('export was not made from this final ODB')
 # Construct only the local geometric assertion from the independently bound
 # exporter/merge, rather than accepting a supplied closure report.
 closure={'schema':'acg.actual-routed-gds-closure.v1','finalOdb':final_odb,
  'actualGds':m['candidate'],'actualMasterCounts':m['masterCounts'],
  'allActualMastersPresent':True,'physicalUnionExact':True,'textIdentityExact':True,
  'kind':'postfill-routed-chip-export','eligibleForFlow':False}
 inventory=final_native_inventory(block,manifest,support_report,authenticated_physical_masters)
 validate_actual_gds_closure(final_odb,m['candidate'],closure,inventory['masterCounts'])
 actual=_collect_final(block,odb);wires=actual['wires']+actual['regularWires']
 graph=check(graph_shapes(actual,['VDD','VSS'])+actual['regularWires'],['VDD','VSS'],10000);_require_pg_graph(graph)
 pg=[s for s in wires if s.get('net') in ('VDD','VSS')];signal=[s for s in wires if s.get('net') not in ('VDD','VSS')]
 screen_stripes(pg,actual['obstacles']+signal,dict(SPACING,via4=800,met5=1600))
 checked(final_odb);checked(m['candidate'])
 result={'finalOdb':final_odb,'actualGds':m['candidate'],'inventory':inventory,'pgGraph':graph,'qualification':'geometry_only'}
 result.update(schema='acg.postfill-gds-bound-geometry-audit.v4',mergeRequest=merge_request,
  mergeResult=merge_result,eligibleForFlow=False,eligibleForPpa=False,
  limitations=['diagnostic only: routed-ODB lineage unverified','not independent DRC/LVS or body/IR qualification'])
 return result
