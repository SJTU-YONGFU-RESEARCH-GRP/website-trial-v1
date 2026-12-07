"""Additive source-bound display-precision and actual CLK-Q row validation."""
import json, math, re
from pathlib import Path
import common_prects_data_repair_v1 as repair


def expected(library_ref):
    from support_role_resolver import lib_groups
    cells = lib_groups(repair.checked(library_ref).read_text(), 'cell')
    pins = {}
    for name in ('research_composed_dff_reset','research_composed_dff_set'):
        body = lib_groups(cells[name], 'pin')
        for pin in ('D','CLK'):
            values = re.findall(r'\bcapacitance\s*:\s*([0-9.eE+-]+)\s*;',body[pin])
            if len(values)!=1: raise ValueError('missing/ambiguous actual measured input cap')
            value=float(values[0])
            if not math.isfinite(value) or value<=0: raise ValueError('nonpositive input cap')
            pins[name+'/'+pin] = value
    return dict(cells=sorted(cells),inputCapacitancePf=pins)


def render(library_ref):
    from cts_checkpoint_v2 import quote
    import common_eda_units_v1 as units
    e=expected(library_ref)
    lines=['set_thread_count 1','read_liberty '+quote(repair.checked(library_ref)),
        units.normalize_tcl('ACG_MODEL_UNITS')]
    lines += ['foreach cell [get_lib_cells *] {puts "ACG_MODEL_CELL\t[get_name $cell]"}']
    for full in e['inputCapacitancePf']:
        lines += ['set p [get_lib_pins '+quote(full)+']',
            'if {[llength $p]!=1} {error "missing actual model input"}',
            'puts "ACG_MODEL_PIN\t'+full+'\t[get_property [lindex $p 0] direction]\t[get_property [lindex $p 0] capacitance]"']
    for name in ('research_composed_dff_reset','research_composed_dff_set'):
        lines += ['puts '+quote('ACG_MODEL_REPORT_BEGIN\t'+name),'report_lib_cell '+quote(name),
            'puts '+quote('ACG_MODEL_REPORT_END\t'+name)]
    lines += ['puts ACG_MODEL_PARSE_COMPLETE']
    return 'set code [catch {\n'+'\n'.join(lines)+'\n} result options]\nif {$code} {puts stderr $result; puts stderr [dict get $options -errorinfo]; exit 1}\nexit 0\n'


def verify(text, library_ref):
    e=expected(library_ref);cells=[];pins={};reports={}
    for line in text.splitlines():
        fields=line.split('\t')
        if fields[0]=='ACG_MODEL_CELL':
            if len(fields)!=2: raise ValueError('bad cell record')
            cells.append(fields[1])
        elif fields[0]=='ACG_MODEL_PIN':
            if len(fields)!=4 or fields[1] in pins: raise ValueError('bad/duplicate input record')
            value=float(fields[3])
            if fields[2].lower()!='input' or not math.isfinite(value) or value<=0:
                raise ValueError('wrong parsed direction/capacitance')
            pins[fields[1]]=value
    if sorted(cells)!=e['cells'] or len(cells)!=len(set(cells)) or set(pins)!=set(e['inputCapacitancePf']):
        raise ValueError('actual parser cell/input inventory differs')
    display_bounds={}
    for pin,value in pins.items():
        # PropertyValue::to_string -> Unit::asString(float_,6), fixed decimals.
        # Float32 source/scale/division roundoff bounded separately from display.
        bound=0.5e-6+4*(2**-24)*abs(e['inputCapacitancePf'][pin])
        display_bounds[pin]=bound
        if abs(value-e['inputCapacitancePf'][pin])>bound:
            raise ValueError('actual parsed cap lies outside six-decimal display bound')
    for name in ('research_composed_dff_reset','research_composed_dff_set'):
        begin='ACG_MODEL_REPORT_BEGIN\t'+name;end='ACG_MODEL_REPORT_END\t'+name
        if text.count(begin)!=1 or text.count(end)!=1: raise ValueError('missing/duplicate actual cell report')
        section=text.split(begin,1)[1].split(end,1)[0]
        if 'Timing arcs' not in section or 'CLK' not in section or 'Q' not in section:
            raise ValueError('actual cell report lacks measured CLK-Q timing arcs')
        arc_lines=[line.strip() for line in section.split('Timing arcs',1)[1].splitlines() if line.strip()]
        starts=[i for i,line in enumerate(arc_lines) if line=='CLK -> Q']
        if len(starts)!=1:raise ValueError('actual CLK-Q arc row unavailable')
        index=starts[0]
        if arc_lines[index+1:index+2]!=['Reg Clk to Q']:raise ValueError('actual CLK-Q role unavailable')
        edges=[]
        for line in arc_lines[index+2:]:
            if line not in ('^ -> ^','^ -> v'):break
            edges.append(line)
        if sorted(edges)!=['^ -> ^','^ -> v']:raise ValueError('actual rising clock Q edges unavailable')
        reports[name]=section
    if text.count('ACG_MODEL_PARSE_COMPLETE')!=1: raise ValueError('native completion unavailable')
    return dict(status='INSTALLED_PARSER_OBSERVATION_ONLY',cells=cells,inputCapacitancePf=pins,
        nativeCellReports=reports,displayCapacitanceErrorBoundPf=display_bounds,sourceCapacitancePf=e['inputCapacitancePf'],actualClkQRegisterArcRowsVerified=True,missingAsyncCapacitance='UNAVAILABLE; not promoted from parser defaults',
        missingConstraintsPower=True,eligibleForFlow=False,eligibleForPpa=False)
