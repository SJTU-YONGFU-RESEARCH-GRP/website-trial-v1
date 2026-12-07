"""Publish read-only event measurements beside the platform check that selected the library."""
import fcntl
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dff_producer import require
from m02_7t_dff_catalog import read, ref
from m02_ibex_finish_from_floorplan import checked, save


def publish(selected, measurements):
    directory = checked(selected['verification']).parent
    candidate = selected['candidate']
    require(directory.parent.name=='qualification' and directory.parent.parent.name==candidate,
            'Different platform qualification directory')
    plan = checked(selected['plan'])
    release = read(checked(selected['releaseReadback']))
    require(release['liberty']==read(plan)['branches']['treatment']['liberty'],
            'Event readback differs from selected plan library')
    with (directory/'selected-event-progress.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        rows = []
        for master,snapshot in measurements.items():
            require(master in release['cells'] and snapshot['candidate']==candidate,'Different selected event master or candidate')
            energy = next((snapshot[k] for k in ('selectedEnergyComparison','eventEnergyComparison','partialEventEnergyComparison')
                           if k in snapshot), None)
            if energy is not None:
                require(energy['liberty']==release['liberty'],'Different selected event-energy library')
            record = dict(master=master,candidate=candidate,check=directory.name,
                          planSha256=selected['plan']['sha256'],measurement=snapshot)
            digest = hashlib.sha256((json.dumps(record,indent=2)+'\n').encode()).hexdigest()
            destination = directory/'selected-event-snapshots'/(digest+'.json')
            destination.parent.mkdir(exist_ok=True)
            if not destination.exists():
                save(destination,record)
            require(ref(destination)['sha256']==digest,'Different platform event snapshot')
            rows.append(dict(master=master,sha256=digest))
        require(len(rows)==2,'Expected both selected DFF measurements')
        result = dict(candidate=candidate,check=directory.name,planSha256=selected['plan']['sha256'],cells=rows)
        save(directory/'selected-event-progress.json',result)
        return result


def publish_coordinate(release, coordinate):
    from m02_selected_dff_domain import run
    web = release/'web-selected-event-power-v1'/coordinate/'candidate/web/web-qualification.json'
    measurements = {}
    for role in ('set','reset'):
        row = run(release,coordinate,role,False,target_web=web)
        master = read(checked(row['request']))['master']
        if row.get('selectedEventReadback',{}).get('passed') is True:
            from m02_selected_assertion_timing import release_constraints
            from m02_read_selected_dff_leakage import verify_selected_quiet
            selected = read(web)
            if master in selected.get('dffSelectedQuiet',{}):
                row['selectedQuietReadback'] = verify_selected_quiet(selected,master,row['request'])
            with TemporaryDirectory() as scratch:
                proof = Path(scratch)/'timing.json'
                release_constraints(web,proof,role)
                timing = read(proof)
            require(timing['qualification']==ref(web) and timing['candidate']==row['candidate']
                    and timing['liberty']==row['selectedEventReadback']['liberty']
                    and set(timing['cells'])=={master} and timing['cells'][master]['template']==row['request'],
                    'Release timing differs from selected event measurement')
            row['selectedReleaseTiming'] = dict(qualification=timing['qualification'],liberty=timing['liberty'],
                                                **timing['cells'][master])
        measurements[master] = row
    from m02_compare_dff_data_arcs import compare
    from m02_7t_dff_catalog import load
    delivery = read(web.parent.parent/'delivery.json')
    require(delivery['qualification']==ref(web),'Data timing delivery selects a different candidate')
    inputs = load(delivery['inputs'])
    data = compare(web,checked(inputs['dataIndex']),Path(inputs['independent']))
    selected = load(read(web)['releaseReadback'])
    for master,row in measurements.items():
        require(data['qualification']==ref(web) and data['candidate']==row['candidate']
                and data['selectedLiberty']==selected['liberty'] and row['targetQualification']==data['qualification']
                and selected['cells'][master]['template']==row['request'],
                'Data timing differs from selected event measurement')
        role = load(row['request'])['asyncControl']['kind']
        arcs = {}
        missing = []
        for kind in ('setup','hold'):
            for edge in ('rise','fall'):
                name = kind+'-'+edge
                arc = data['arcs'].get(role+'-'+name)
                if arc and arc['accepted']:
                    require(arc['master']==master,'Data timing belongs to another DFF')
                    arcs[name] = arc
                else:
                    missing.append(name)
        row['selectedDataTiming'] = dict(qualification=data['qualification'],liberty=data['selectedLiberty'],template=row['request'],
                                         arcs=arcs,remaining=missing)
    return publish(read(web),measurements)


if __name__=='__main__':
    import argparse
    from m02_selected_dff_domain import COORDINATES
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release',type=Path)
    parser.add_argument('coordinate',choices=COORDINATES)
    args = parser.parse_args()
    print(json.dumps(publish_coordinate(args.release.resolve(),args.coordinate),indent=2))
