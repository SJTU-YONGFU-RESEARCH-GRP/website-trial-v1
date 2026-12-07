"""Prepare an isolated upper-metal D-access checkpoint from a verified research route."""
import fcntl
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from m02_dff_routing_view import routing_view
from m02_sampled_routing_recovery import checked, finished_route, read, ref, save

TOOLS = Path(__file__).resolve().parent


def checkpoint(plan_path, execute, include_met2=False):
    plan = read(plan_path)
    branch = plan_path.parent/'research'
    receipt = branch/'global-route.json'
    route = read(receipt)
    attempt = checked(route['log']).parent
    if attempt.parent != branch or finished_route(plan_path,'research',attempt,route['command'],route['timeoutSeconds']) != route:
        raise ValueError('Expected the selected research global route')
    db = checked(route['database'])
    guide = checked(route['guide'])
    exe, = plan['branches']['research']['effective']['OPENROAD_EXE']
    lef, = [Path(item.split('=',1)[1]) for item in route['command'] if item.startswith('SC_LEF=')]
    view = routing_view(lef.read_text(), include_met2)
    target = 'research_nand_dff_reset_v1'
    start = view.index('MACRO '+target+'\n')
    end = view.index('\nEND '+target+'\n',start)+len('\nEND '+target+'\n')
    macro = 'VERSION 5.8 ;\n'+view[start:end]+'END LIBRARY\n'
    destination = branch/('reset-d-met23-routing-view' if include_met2 else 'reset-d-routing-view')
    result_db = destination/'checkpoint.odb'
    binding = dict(point=plan['point'], seed=plan['seed'], source=ref(receipt), sourceLef=ref(lef),
                   scope='diagnostic global-route checkpoint')
    if not execute and not destination.exists():
        return dict(**binding,status='ready',destination=str(result_db))
    with destination.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        existing = destination.exists()
        with TemporaryDirectory(dir=branch) as tmp:
            stage = Path(tmp)
            publish = stage/'publish'
            publish.mkdir()
            source_def = stage/'original.def'
            rebuilt = result_db if existing else publish/result_db.name
            library = stage/'diagnostic-reset.lef'
            library.write_text(macro)
            env = dict(os.environ,M02_SOURCE_DB=str(db),M02_SOURCE_DEF=str(source_def),M02_VIEW_DB=str(rebuilt),
                       M02_VIEW_LEF=str(library),M02_INCLUDE_MET2=str(int(include_met2)),M02_VIEW_GEOMETRY=str(stage/'geometry.json'))
            verify = stage/'readback.tcl'
            verify.write_text('read_db $::env(M02_VIEW_DB)\nwrite_def roundtrip.def\nwrite_guides roundtrip.guide\n')
            if existing:
                export = stage/'source.tcl'
                export.write_text('read_db $::env(M02_SOURCE_DB)\nwrite_def $::env(M02_SOURCE_DEF)\n')
            else:
                export = TOOLS/'m02_apply_dff_routing_view.tcl'
            for args in ([str(export)],[str(verify)],['-python',str(TOOLS/'m02_check_dff_routing_view.py')]):
                completed = subprocess.run([exe,'-no_init','-threads','1','-exit',*args],cwd=stage,env=env,
                               stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180)
                if completed.returncode:
                    raise ValueError('OpenROAD checkpoint verification failed: '+completed.stdout[-3000:])
            def_hash = ref(source_def)['sha256']
            if def_hash!=ref(stage/'roundtrip.def')['sha256'] or ref(guide)['sha256']!=ref(stage/'roundtrip.guide')['sha256']:
                raise ValueError('Converted checkpoint changed the chip layout or routing guides')
            record = dict(**binding,database=dict(ref(rebuilt),path=str(result_db)),defSha256=def_hash,
                          guide=route['guide'],geometry=read(stage/'geometry.json'))
            if existing:
                if read(destination/'checkpoint.json') != record:
                    raise ValueError('Archived record differs from the reopened research checkpoint')
                return record
            save(publish/'checkpoint.json',record)
            publish.rename(destination)
            return record
