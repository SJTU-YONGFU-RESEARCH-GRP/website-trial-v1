"""Installed minimum-period report plus SI witness; never a worst-slack proxy."""
import math
from pathlib import Path
import re

SEMANTICS = ('OpenSTA same-clock same-transition max check/output-delay endpoints; '
             'multicycle paths excluded; input/output paths explicitly included')
NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'


def hook(report, endpoints, marker='ACG_CLOCK_MIN'):
    for p in (report,endpoints):
        if not Path(p).is_absolute() or any(c in str(p) for c in '{}\n\r'):
            raise ValueError('safe absolute report paths required')
    if not re.fullmatch('[A-Z_]+',marker):
        raise ValueError('fixed marker identifier required')
    return '\n'.join([
        'set acg_min_clks [all_clocks]',
        'if {[llength $acg_min_clks] != 1} {error "one minimum-period clock required"}',
        'set acg_min_clk [lindex $acg_min_clks 0]',
        'if {![llength [info commands sta::find_clk_min_period]]} {error "minimum-period API unavailable"}',
        'set acg_min_si [sta::find_clk_min_period $acg_min_clk 1]',
        'puts [join [list '+marker+' [binary encode hex [get_property $acg_min_clk full_name]] [sta::time_ui_sta 1.0] $acg_min_si] " "]',
        'report_clock_min_period -include_port_paths > {'+str(report)+'}',
        'report_checks -path_delay max -format full_clock_expanded -digits 9 > {'+str(endpoints)+'}'
    ])+'\n'


def parse(log,report,expected_clock,marker='ACG_CLOCK_MIN'):
    matches = re.findall(r'(?m)^'+re.escape(marker)+r' ([0-9a-f]+) ('+NUMBER+r') ('+NUMBER+r')$',log)
    if len(matches) != 1:
        raise ValueError('one native minimum-period SI witness required')
    clock_hex,scale,seconds = matches[0]
    if bytes.fromhex(clock_hex).decode() != expected_clock:
        raise ValueError('minimum-period clock identity differs')
    scale,seconds = float(scale),float(seconds)
    if not all(math.isfinite(x) and x>0 for x in (scale,seconds)):
        raise ValueError('minimum-period unavailable: zero/nonfinite is not a finite timing bound')
    rows = re.findall(r'(?m)^\s*(\S+) period_min = ('+NUMBER+r') fmax = ('+NUMBER+r')\s*$',report)
    if len(rows)!=1 or rows[0][0]!=expected_clock:
        raise ValueError('one named-clock actual report row required')
    ui,mhz = float(rows[0][1]),float(rows[0][2])
    expected_ui = seconds/scale
    expected_mhz = 1e-6/seconds
    if not all(math.isfinite(x) and x>0 for x in (ui,mhz)):
        raise ValueError('reported minimum-period unavailable')
    # Installed Search.tcl prints both values with two fractional digits.
    if abs(ui-expected_ui) > .0050001+abs(expected_ui)*2e-7:
        raise ValueError('report period disagrees with native SI witness/units')
    if abs(mhz-expected_mhz) > .0050001+abs(expected_mhz)*2e-7:
        raise ValueError('report MHz disagrees with native SI witness')
    return dict(clock=expected_clock,minimumClockPeriodNs=seconds*1e9,
        maxFrequencyMHz=expected_mhz,reportedPeriodUi=ui,reportedFmaxMHz=mhz,
        reportTimeScaleSeconds=scale,method='static-timing-clock-minimum-period',
        includePortPaths=True,endpointSemantics=SEMANTICS,
        eligibleForPpa=False,signoff=False)
