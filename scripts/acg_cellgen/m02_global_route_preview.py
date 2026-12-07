"""Export and check the placed chip at an admitted M02 global-route checkpoint."""
import fcntl
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from m02_finish_replayed_pair import research_stream_options, resolved_make_inputs
from m02_ibex_finish_evidence import verify_stream_placement
from m02_sampled_routing_recovery import checked, finished_route, read, ref, runtime_environment, save


def preview(plan_path, side, execute):
    plan = read(plan_path)
    branch = plan_path.parent/side
    route_file = branch/'global-route.json'
    route = read(route_file)
    attempt = checked(route['log']).parent
    if attempt.parent != branch or finished_route(plan_path, side, attempt, route['command'], route['timeoutSeconds']) != route:
        raise ValueError('Preview requires the verified global route from the selected branch')
    return export_preview(plan, side, route_file, route, 'global-route', execute)


def export_preview(plan, side, route_file, route, stage_name, execute):
    if read(route_file) != route:
        raise ValueError('Route evidence differs from the selected checkpoint')
    branch = route_file.parent
    db = checked(route['database'])
    base = plan['branches'][side]['command'][:-1]
    cfg = plan['branches'][side]['effective']
    openroad, = cfg['OPENROAD_EXE']
    # KLayout may only appear in the stored command, outside the audited routing variables.
    klayout, = resolved_make_inputs(base, ('KLAYOUT_EXE',))['KLAYOUT_EXE']
    destination = branch/(stage_name+'-preview')
    stream = destination/'preview.gds'
    binding = dict(point=plan['point'],seed=plan['seed'],side=side,checkpoint=stage_name,
                   route=ref(route_file),database=route['database'])
    if not execute and not destination.exists():
        return dict(**binding,status='ready',destination=str(stream))
    with (branch/'preview.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if destination.exists():
            saved = read(destination/'preview.json')
            expected = dict(**binding,gds=ref(stream),layout=verify_stream_placement(db,stream,openroad,klayout))
            if saved != expected:
                raise ValueError('Preview differs from the verified checkpoint')
            return expected
        with TemporaryDirectory(dir=branch) as temp:
            stage = Path(temp)
            publish = stage/'publish'
            publish.mkdir()
            cmd = [arg for arg in base if not arg.startswith('WORK_HOME=')] + ['WORK_HOME='+str(stage/'work')]
            if side == 'research':
                cmd += research_stream_options(cmd,stage)
            paths = resolved_make_inputs(cmd, ('RESULTS_DIR','LOG_DIR','GDS_FINAL_FILE'))
            results = Path(paths['RESULTS_DIR'][0])
            results.mkdir(parents=True)
            Path(paths['LOG_DIR'][0]).mkdir(parents=True)
            export = stage/'export.tcl'
            export.write_text('read_db {'+str(db)+'}\nwrite_def {'+str(results/'6_final.def')+'}\nexit\n')
            with (stage/'stream.log').open('w+b') as log:
                for command in ([openroad,'-no_init','-threads','1','-exit',str(export)],cmd+['do-gds']):
                    result = subprocess.run(command,env=runtime_environment(plan),stdout=log,stderr=subprocess.STDOUT)
                    if result.returncode:
                        log.seek(max(0,log.tell()-4096))
                        raise ValueError('Preview export failed: '+log.read().decode(errors='replace'))
            gds = publish/'preview.gds'
            os.replace(paths['GDS_FINAL_FILE'][0],gds)
            layout = verify_stream_placement(db,gds,openroad,klayout)
            record = dict(**binding,gds=dict(ref(gds),path=str(stream)),layout=layout)
            save(publish/'preview.json',record)
            publish.rename(destination)
            return record
