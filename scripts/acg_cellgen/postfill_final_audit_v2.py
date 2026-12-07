"""Actual exported-GDS-bound native post-fill geometry audit, diagnostic only.

The routed-ODB replay chain and all physical qualification gates remain outside
this function. A caller-provided GDS-closure boolean is never accepted.
"""
from paired_split_pdn_handoff_v1 import _audit_final_block_unbound,checked
from postfill_merge_provenance_v1 import verify as verify_merge

def audit_block(block,odb,final_odb,merge_request,merge_result,merge_invocation,merge_process,manifest,support_report):
 checked(final_odb)
 m=verify_merge(merge_request,merge_result,merge_invocation,merge_process)
 if m['inputOdb']!=final_odb:raise ValueError('export was not made from this final ODB')
 # Construct only the local geometric assertion from the independently bound
 # exporter/merge, rather than accepting a supplied closure report.
 closure={'schema':'acg.actual-routed-gds-closure.v1','finalOdb':final_odb,
  'actualGds':m['candidate'],'actualMasterCounts':m['masterCounts'],
  'allActualMastersPresent':True,'physicalUnionExact':True,'textIdentityExact':True,
  'kind':'postfill-routed-chip-export','eligibleForFlow':False}
 result=_audit_final_block_unbound(block,odb,final_odb,m['candidate'],closure,manifest,support_report)
 result.update(schema='acg.postfill-gds-bound-geometry-audit.v2',mergeRequest=merge_request,
  mergeResult=merge_result,eligibleForFlow=False,eligibleForPpa=False,
  limitations=['diagnostic only: routed-ODB lineage unverified','not independent DRC/LVS or body/IR qualification'])
 return result
