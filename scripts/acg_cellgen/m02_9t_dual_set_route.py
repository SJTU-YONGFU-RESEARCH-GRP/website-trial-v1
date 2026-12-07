"""Replay the verified local metal bridges on the matching 9T dual-access SET layout."""
import fcntl
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_latch_assembly_v1 import OR, PLATFORM, checked_work, run
from m02_buffer_placement import checked, load, read, ref, save
from m02_interdigit_latch_source import record_route_diagnostics
from m02_sampled_signal_connectivity import verify

ORIGINAL_DEF = 'ae39ab064363120b90fe4045bf57be5c59312d6eb60acbc76da6ec7836b76bf0'
REPAIRED_DEF = 'd3a362a50bb76b3f95b33c919870d34b38d48205bc294f6343228489159e7f68'


def repair_if_available(campaign, point):
    from m02_interdigit_dff_source import verify as verify_schematic
    schematic = load(read(verify_schematic(campaign, point, 'DFF_SET'))['inputs']['schematic'])
    context = load(schematic['source'])
    parent_routes = context['parentRoutes']
    base = checked(parent_routes['inv']).parent/'dff_set-layout'
    if not base.is_dir():
        return None
    patch = Path(__file__).with_suffix('.patch')
    with (base/'set-bridges.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for rejection in sorted(base.glob('attempt-*/rejected-route.json')):
            old = rejection.parent
            rejected = read(rejection)
            recipe = rejected['recipe']
            if (recipe['parentRoutes'] != parent_routes or recipe['sourceSha256'] != schematic['reference']['sha256']
                    or ref(old/'routed.def')['sha256'] != ORIGINAL_DEF):
                continue
            checked_work(old)
            for tool in recipe['tools']:
                checked(tool)
            diagnostics = load(rejected['diagnostics'])
            if diagnostics['files']['routed.def'] != ref(old/'routed.def'):
                raise ValueError('Rejected routing database differs from the bridge source')
            recipe = dict(recipe, bridgeInputs=[ref(old/'routed.def'), ref(rejection), ref(patch), ref(Path(verify.__code__.co_filename).resolve()), ref(Path(__file__))])
            for result in sorted(old.glob('verified-bridges-*/detailed-route.json')):
                prior = read(result)
                if prior['recipe'] == recipe:
                    checked_work(result.parent)
                    bounds = load(prior['bounds'])
                    if (bounds.get('disconnectedSignals') == {} and not bounds['outside']
                            and bounds['database'] == ref(result.parent/'routed.odb')
                            and bounds['plan'] == ref(result.parent/'plan.json')):
                        return result
            work = Path(mkdtemp(dir=old, prefix='verified-bridges-'))
            for kind in ('inv','nand'):
                (work/kind).symlink_to(old/kind,target_is_directory=True)
            for name in ('inputs.json','reference.sp','plan.json','cards.json','preflight.tcl','cell.def'):
                shutil.copyfile(old/name, work/name)
            fixed = work/'repair.def'
            subprocess.run(['patch','--batch','--fuzz=0','-o',fixed,old/'routed.def',patch],check=True)
            if ref(fixed)['sha256'] != REPAIRED_DEF:
                raise ValueError('Metal bridge replay differs from verified geometry')
            commands = [f"read_lef {PLATFORM/'lef/sky130_fd_sc_hd.tlef'}",
                        f"read_lef {work/'inv/inv.lef'}", f"read_lef {work/'nand/nand.lef'}",
                        f"read_def {fixed}", 'if {![design_is_routed -verbose]} {error "Unconnected"}',
                        f"write_db {work/'routed.odb'}", f"write_def {work/'routed.def'}",
                        f"drt::check_drc -output_file {work/'route-drc.rpt'}", 'exit']
            (work/'route.tcl').write_text('\n'.join(commands)+'\n')
            prepared = read(old/'prepared.json')
            prepared['refs'] = {str(work/Path(k).name):ref(work/Path(k).name)['sha256'] for k in prepared['refs']}
            prepared['refs'][str(fixed)] = REPAIRED_DEF
            save(work/'prepared.json',prepared)
            checked_work(work)
            run(work,'route',[str(OR),'-no_init','-exit',str(work/'route.tcl')],60)
            record_route_diagnostics(work)
            bounds = verify(work,OR,run)
            report = work/'route-drc.rpt'
            if bounds['outside'] or bounds['disconnectedSignals'] or report.stat().st_size:
                raise ValueError(f'Corrected SET geometry failed native verification in {work}')
            result = work/'detailed-route.json'
            save(result,dict(recipe=recipe,bounds=ref(work/'wire-bounds.json'),parentRoutes=parent_routes,
                             sourceSha256=schematic['reference']['sha256'],plan=ref(work/'plan.json'),
                             database=ref(work/'routed.odb'),drc=ref(report),defFile=ref(work/'routed.def')))
            return result
    return None
