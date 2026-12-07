"""CTS-only project exploration ceiling; never an electrical/reliability limit."""
import re
from support_role_resolver import lib_groups
POLICY=dict(schemaVersion='acg.cts-exploration-ceiling.v1',maxCapacitancePf=.04,
    maxInputSlewNs=.1,electricalLimitQualified=False,eligibleForPpa=False)
DECLARATION='\n      /* Project exploration ceiling, not a measured electrical maximum. */\n      max_capacitance : 0.04;\n'
def configuration_tcl(policy):
    if policy!=POLICY:raise ValueError('unsupported explicit exploration policy')
    return ('set_cmd_units -time ns -capacitance pF\n'
        'set acg_cap_si [sta::capacitance_ui_sta 0.04]\n'
        'set acg_slew_si [sta::time_ui_sta 0.1]\n'
        'if {abs($acg_cap_si/4e-14-1)>1e-6 || abs($acg_slew_si/1e-10-1)>1e-6} {error "CTS unit conversion differs"}\n'
        'configure_cts_characterization -max_cap $acg_cap_si -max_slew $acg_slew_si\n'
        'puts "ACG_CTS_EXPLORATION_CEILING $acg_cap_si $acg_slew_si NOT_ELECTRICAL_LIMIT"\n')
def buffer_derivative(source,master,pin):
    if not re.search(r'capacitive_load_unit\s*\(\s*1(?:\.0*)?\s*,\s*"?pf"?\s*\)',source,re.I):
        raise ValueError('exact pF Liberty units required')
    if not re.search(r'time_unit\s*:\s*"1ns"\s*;',source):raise ValueError('exact ns units required')
    cells=lib_groups(source,'cell');cell=cells[master];body=lib_groups(cell,'pin')[pin]
    if not re.search(r'\bdirection\s*:\s*"?output"?\s*;',body):raise ValueError('output pin required')
    if re.search(r'\bmax_capacitance\s*:',body):raise ValueError('existing output ceiling must not be overwritten')
    for kind in ('cell_rise','cell_fall','rise_transition','fall_transition'):
        tables=lib_groups(body,kind)
        if len(tables)!=1:raise ValueError('one actual buffer timing table required')
        table=next(iter(tables.values()))
        for axis,want in ((1,[.02,.1]),(2,[.01,.02,.04])):
            matches=re.findall(r'\bindex_'+str(axis)+r'\s*\(\s*"([^"]+)"\s*\)',table)
            if len(matches)!=1 or [float(x.strip()) for x in matches[0].split(',')]!=want:
                raise ValueError('actual table grid does not bind exploration ceiling')
    if cell.count(body)!=1 or source.count(cell)!=1:raise ValueError('ambiguous derivative location')
    derived_cell=cell.replace(body,DECLARATION+body,1)
    result=source.replace(cell,derived_cell,1)
    if result.replace(DECLARATION,'',1)!=source:raise ValueError('measured body changed')
    return result
