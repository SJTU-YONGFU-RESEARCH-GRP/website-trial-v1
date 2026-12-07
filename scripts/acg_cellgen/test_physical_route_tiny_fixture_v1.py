import pytest
from physical_route_tiny_fixture_v1 import render,write

def test_tiny_real_library_two_independent_five_stage_chains(tmp_path):
 d,s=render();assert d.count(' sky130_fd_sc_hd__inv_1 + PLACED')==10
 assert d.count('\n- clk')==8 and d.count('\n- data')==8
 assert 'get_ports clk_i' in s and 'period 100' in s
 write(tmp_path/'new')
 with pytest.raises(ValueError):write(tmp_path/'new')
