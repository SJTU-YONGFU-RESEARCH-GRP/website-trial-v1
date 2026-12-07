"""Measure quiet states on a web-selected DFF whose published view already carries clock widths."""
import argparse
import fcntl
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from m02_7t_dff_catalog import load, read, ref
from m02_candidate_clock_widths import inspect
from m02_dff_clock_width_view import probe as probe_clock
from m02_dff_quiet_leakage import quiet_states, state_id
from m02_dff_quiet_leakage_view import probe as probe_leakage
from m02_ibex_finish_from_floorplan import checked, save
from m02_selected_dff_quiet import acquire
from m02_selected_dff_quiet_views import render


def measure(release, role, output):
    inventory = inspect(release)
    cell = inventory['cells'][role]
    request = load(cell['template'])
    widths = cell['publishedPs']
    if any(value is None for value in widths.values()):
        raise ValueError('Both published clock widths required')
    delivery = read(release/'delivery.json')
    pair = load(delivery['inputs'])['pair'][cell['master']]
    published = load(pair['publication'])
    base = checked(pair['liberty'])
    if published['liberty'] != pair['liberty'] or load(published['characterization'])['request']['sha256'] != cell['template']['sha256']:
        raise ValueError('Published timing cell differs from web selection')
    web = load(inventory['qualification'])
    selected = web['missingTreatmentMeasurements'][cell['master']]['selectedLeakageStates']
    baseline = load(request['leakageEvidence'])
    for key,field in [('netlist','extractedNetlist'),('models','models'),('modelEntry','modelEntry'),('conditions','conditions')]:
        if baseline[key] != request[field]:
            raise ValueError('Baseline leakage input differs: '+key)
    for binding in [request['extractedNetlist'],request['modelEntry'],*request['models']]:
        checked(binding)
    control = 'R' if role=='DFF_RESET' else 'S'
    reference = {state_id(dict(C=s['clk'],D=s['d'],Q=s['q'],**{control:1})):s['leakageWatts'] for s in baseline['states']}
    states = {state_id(s):s for s in quiet_states('rising_'+request['asyncControl']['kind']+'_dff',0)}
    if (len(reference)!=4 or reference.keys()!=selected['explicitWatts'].keys()
            or set(selected['missingStates'])!=states.keys()-reference.keys()
            or len(states)!=12 or any(not math.isclose(v,selected['explicitWatts'][k],rel_tol=1e-6) for k,v in reference.items())):
        raise ValueError('Selected leakage differs from published baseline')
    identity = dict(candidate=inventory['candidate'],qualification=inventory['qualification'],cell=cell,
                    publication=pair['publication'],baseLiberty=pair['liberty'])
    output.mkdir(parents=True,exist_ok=True)
    with (output/'measurement.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        marker = output/'inputs.json'
        if marker.exists() and read(marker)!=identity:
            raise ValueError('Leakage directory belongs to another selection')
        save(marker,identity)
        rows = {}
        for key,state in sorted(states.items()):
            captures = {}
            watts = {}
            for side in ('direct','alternate'):
                watts[side],captures[side] = acquire(request,state,side=='alternate',output/key/side,lock)
                if key in reference and not math.isclose(watts[side],reference[key],rel_tol=.05):
                    raise ValueError('Steady leakage differs from baseline for '+key)
            if not math.isclose(watts['direct'],watts['alternate'],rel_tol=.05):
                raise ValueError('Steady leakage depends on preparation for '+key)
            rows[key] = dict(state=state,watts=watts,captures=captures)
            save(output/'progress.json',dict(inputs=ref(marker),states=rows))
        result = dict(inputs=ref(marker),measurements=ref(output/'progress.json'),views={})
        for side in ('direct','alternate'):
            values = {k:(row['state'],row['watts'][side]) for k,row in rows.items()}
            view = output/(side+'.lib')
            text = render(request,base.read_text(),values)
            if view.exists() and view.read_text()!=text:
                raise ValueError('Prior leakage view differs')
            view.write_text(text)
            with TemporaryDirectory() as temp:
                work = Path(temp)
                leakage = probe_leakage(view,request,values,work)
                timing = {level:probe_clock(request,view,level,value,work) for level,value in widths.items()}
            result['views'][side] = dict(liberty=ref(view),openstaWatts=leakage,openstaClockPs=timing)
        save(output/'verification.json',result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('role',choices=('DFF_RESET','DFF_SET'))
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    measure(args.release.resolve(),args.role,args.output.resolve())
