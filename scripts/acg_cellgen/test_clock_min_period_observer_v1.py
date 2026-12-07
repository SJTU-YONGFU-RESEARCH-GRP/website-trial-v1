import pytest
import clock_min_period_observer_v1 as m

@pytest.mark.parametrize('scale,reported',[(1e-9,'.59'),(1e-12,'591.00')])
def test_units_roundtrip(scale,reported):
    value=m.parse('ACG_CLOCK_MIN 63616c '+str(scale)+' 5.91e-10',
        'cal period_min = '+reported+' fmax = 1692.05','cal')
    assert value['minimumClockPeriodNs']==pytest.approx(.591)
    assert value['maxFrequencyMHz']==pytest.approx(1692.047377326565)
    assert value['includePortPaths'] is True

@pytest.mark.parametrize('log,report',[
    ('','cal period_min = .59 fmax = 1692.05'),
    ('ACG_CLOCK_MIN 63616c 1e-9 0','cal period_min = 0 fmax = INF'),
    ('ACG_CLOCK_MIN 63616c 1e-9 5.91e-10','other period_min = .59 fmax = 1692.05'),
    ('ACG_CLOCK_MIN 63616c 1e-9 5.91e-10','cal period_min = 591 fmax = 1692.05'),
    ('ACG_CLOCK_MIN 63616c 1e-9 5.91e-10','cal period_min = .59 fmax = 1.69'),
])
def test_unavailable_wrong_units_and_identity(log,report):
    with pytest.raises(ValueError): m.parse(log,report,'cal')

def test_hook_uses_actual_command():
    script=m.hook('/tmp/min.rpt','/tmp/end.rpt')
    assert 'report_clock_min_period -include_port_paths >' in script
    assert 'sta::find_clk_min_period $acg_min_clk 1' in script
    assert 'worst_slack' not in script
