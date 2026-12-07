"""Explicit installed-verified command units for paired diagnostic EDA.
This changes command/report units, never Liberty body values or table domains.
"""
import json
import math
from pathlib import Path
from paired_physical_flow_v1 import checked

NAMES=('time','capacitance','resistance','distance','voltage','current','power','area')
SCALES=(1e-9,1e-12,1e3,1e-6,1.,1e-3,1e-3,1e-12)
WIRE_RC=(1205650.,1.72375e-10,166281.,2.14962e-10)
DECLARATION=dict(time='ns',capacitance='pF',resistance='kohm',distance='um',
                 voltage='V',current='mA',power='mW',area='um^2')

def validate_policy(plan):
    p=plan['commonPolicy']['commandUnits']
    if p.get('schemaVersion')!='acg.common-eda-command-units.v1' or p.get('units')!=DECLARATION:
        raise ValueError('exact common command-unit policy required')
    receipt=json.loads(checked(p['installedProbe']).read_text())
    if receipt.get('status')!='PAIRED_NORMALIZED_UNITS_RC_EQUAL' or receipt.get('inputsUnchanged') is not True:
        raise ValueError('successful installed unit/RC probe required')
    probe=json.loads(checked(receipt['plan']).read_text())
    if probe['openroad']!=plan['openroad'] or probe['setRc']!=plan['setRC']:
        raise ValueError('installed unit/RC probe tool or RC source differs')
    for branch in ('reference','treatment'):
        if probe['branches'][branch]['library']!=plan['branches'][branch]['library']:
            raise ValueError('installed unit probe library differs')
        observation=receipt['branches'][branch]
        if observation['process'].get('exitCode')!=0 or observation['process'].get('groupAbsent') is not True:
            raise ValueError('installed unit probe process not verified')
        normalized=observation['observation']['NORMALIZED']
        compare(normalized['unitsSi'],SCALES)
        compare(normalized['wireRcSi'],WIRE_RC)
    return p

def compare(values,expected):
    if len(values)!=len(expected):raise ValueError('native unit/RC record arity differs')
    for value,want in zip(values,expected):
        if isinstance(value,bool):raise ValueError('native unit/RC must be numeric')
        try:number=float(value)
        except (TypeError,ValueError):raise ValueError('native unit/RC unavailable') from None
        if not math.isfinite(number) or not math.isclose(number,want,rel_tol=2e-6,abs_tol=0):
            raise ValueError('native command units or physical RC differs')

def normalize_tcl(tag):
    # Installed set_cmd_units accepts -power but ignores it. Explicit scale setter
    # was tested independently on both exact libraries; do not trust the wrapper.
    return '\n'.join([
        'proc acg_common_assert_close {actual expected} {',
        ' if {![string is double -strict $actual] || abs($actual-$expected)>2e-6*abs($expected)} {error \"common command-unit/RC mismatch\"}',
        '}',
        'set_cmd_units -time ns -capacitance pF -resistance kohm -distance um -voltage V -current mA',
        'sta::set_cmd_unit_scale power 0.001', units_tcl(tag)])+'\n'

def units_tcl(tag):
    return '\n'.join(['set acg_units {}','set acg_unit_roundtrip {}',
        'foreach unit {'+' '.join(NAMES)+'} {',
        ' set scale [sta::${unit}_ui_sta 1.0]',
        ' lappend acg_units $scale',
        ' lappend acg_unit_roundtrip [sta::${unit}_sta_ui $scale]','}',
        'puts "'+tag+'_UNITS $acg_units"',
        'puts "'+tag+'_ROUNDTRIP $acg_unit_roundtrip"',
        'foreach actual $acg_units expected {'+' '.join(map(str,SCALES))+'} {acg_common_assert_close $actual $expected}',
        'foreach actual $acg_unit_roundtrip {acg_common_assert_close $actual 1.0}'])

def rc_tcl(tag):
    return '\n'.join(['set acg_scene [sta::cmd_scene]',
        'set acg_wire_rc [list [est::wire_signal_resistance $acg_scene] [est::wire_signal_capacitance $acg_scene] [est::wire_clk_resistance $acg_scene] [est::wire_clk_capacitance $acg_scene]]',
        'puts "'+tag+'_RC $acg_wire_rc"',
        'foreach actual $acg_wire_rc expected {'+' '.join(map(str,WIRE_RC))+'} {acg_common_assert_close $actual $expected}'])+'\n'

def record(text,tag,expected):
    rows=[line.split()[1:] for line in text.splitlines() if line.startswith(tag+' ')]
    if len(rows)!=1:raise ValueError('native unit/RC record missing or duplicate: '+tag)
    compare(rows[0],expected)
    return [float(v) for v in rows[0]]

def verify(text):
    out={}
    for tag in ('ACG_COMMON_BEFORE_RC','ACG_COMMON_AFTER_SOURCE','ACG_COMMON_FINAL'):
        out[tag]=dict(unitsSi=record(text,tag+'_UNITS',SCALES),
                      roundTrip=record(text,tag+'_ROUNDTRIP',[1.]*8))
    out['wireRcSi']=record(text,'ACG_COMMON_AFTER_SOURCE_RC',WIRE_RC)
    out['finalWireRcSi']=record(text,'ACG_COMMON_FINAL_RC',WIRE_RC)
    return out
