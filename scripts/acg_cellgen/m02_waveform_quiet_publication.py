"""Construct native DFF leakage records from a selected cell's two waveform preparations."""
from m02_7t_dff_catalog import load
from m02_ibex_finish_from_floorplan import checked
from m02_selected_quiet_producer import measurements
from m02_release_data_constraints import selections


def native_quiet_records(timing, binding):
    proof = load(binding)
    identity = load(load(proof['progress'])['inputs'])
    qualification = load(identity['qualification'])
    plan = load(qualification['plan'])
    library = checked(qualification['library']).parent
    cell = selections(library)[timing['asyncControl']['kind']]
    if (identity['selected'] != plan['branches']['treatment']['liberty']
            or cell['master'] != timing['master'] or cell['request'] != identity['request']):
        raise ValueError('Quiet waveforms belong to a different selected cell')
    checked(identity['selected'])
    direct = measurements(timing, binding)
    states = proof['states']
    watts = dict(direct={key: value for key, (_, value) in direct.items()},
                 independent={key: row['alternateWatts'] for key, row in states.items()})
    return dict(selectedQuiet=dict(source=binding, watts=watts),
                leakage=dict(schemaVersion='acg.dff-selected-quiet-states.v1', evidence=binding,
                             method='Integrated steady-state ngspice supply current',
                             policy='Maximum measured direct leakage across all twelve legal states',
                             cellLeakagePowerWatts=max(watts['direct'].values()),
                             states=[dict(stateId=key, state=state, leakageWatts=value)
                                     for key, (state, value) in direct.items()]))
