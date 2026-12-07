import pytest
from buffer_frame import FRAME_NM,PG_EXTENSIONS_NM,validate_signal_bounds

def test_actual_retained_route_landing_fits_honest_site_frame():
    actual=(26745,4935,27075,5265)
    assert actual[2]>27060
    validate_signal_bounds(actual)
    assert (FRAME_NM[2]-FRAME_NM[0])==25200
    assert (FRAME_NM[2]-FRAME_NM[0])%30==0
    assert FRAME_NM[3]-FRAME_NM[1]==2700

def test_real_pg_extensions_cover_new_frame_without_moving_old_rail():
    assert PG_EXTENSIONS_NM==((27060,6030,27090,6170),(27060,3330,27090,3470))
    assert all(x2-x1==30 and y2-y1==140 and x2==FRAME_NM[2] for x1,y1,x2,y2 in PG_EXTENSIONS_NM)

@pytest.mark.parametrize('box',[(26745,4935,27091,5265),(2000,6100,2100,6101),(1889,3400,2000,3500)])
def test_correction_does_not_waive_other_signal_overhang(box):
    with pytest.raises(ValueError):validate_signal_bounds(box)
