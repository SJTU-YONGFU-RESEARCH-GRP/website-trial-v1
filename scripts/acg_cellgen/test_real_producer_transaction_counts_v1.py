"""Actual decorated placement kernel, with unavailable upstream boundary intercepted.

This measures repeated real recheck/derived kernels, not a full EDA chain.
"""
import collections
import sys
from pathlib import Path
import pytest
import paired_stage_provenance_v1 as proof
import fresh_repaired_area_placement_v1 as placement
from test_fresh_repaired_area_placement_v1 import prepared
from test_fresh_repaired_area_floorplan_v1 import prepared as floor_prepared
from test_fresh_pre_cts_repair_v1 import prepared as repair_prepared
from test_paired_staged_flow_v1 import setup


def test_actual_recheck_and_derived_repeat_once_per_transaction(prepared):
    s,pair,stage,request=prepared;req=proof.read(request)
    counts=collections.Counter()
    source=str(Path(placement.__file__).resolve())
    def profile(frame,event,arg):
        if event=='call' and frame.f_code.co_filename==source and frame.f_code.co_name in ('recheck','derived'):
            counts[frame.f_code.co_name]+=1
    old=sys.getprofile();sys.setprofile(profile)
    try:
        for repeats in (1,2,3,4,5):
            counts.clear()
            def evaluate():
                for _ in range(repeats):
                    assert placement.recheck(req)==(pair['effective'],pair['branches'])
            proof.fenced_evaluate(s.run,'placement',evaluate)
            assert counts=={'recheck':1,'derived':1}
    finally:sys.setprofile(old)
