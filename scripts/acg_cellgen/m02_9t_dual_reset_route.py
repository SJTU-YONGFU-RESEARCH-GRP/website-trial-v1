"""Rebuild the verified 9T RESET wiring on the matching native placement."""
import fcntl
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from m02_buffer_placement import read, ref, save
from m02_interdigit_latch_source import route_latch, record_route_diagnostics
from m02_7t_latch_assembly_v1 import OR, PLATFORM, checked_work, run
from m02_sampled_cell_wire_bounds import verify

PLACEMENT = '0206a328609972d09bb3d63753ebbe39e860b68c5832f3acdcdc8611654f8355'
REPAIRED = '29bbb190fc6ec6f8593f66aa2341df5cd58cd48378f40c506f462df73ec105ae'


def route_reset(campaign, point):
    placement = route_latch(campaign, point, 'DFF_RESET', placement_only=True)
    base = placement.parent
    source = base/'cell.def'
    placement_hash = ref(source)['sha256']
    if placement_hash == PLACEMENT:
        patch = Path(__file__).with_suffix('.patch')
        expected = REPAIRED
    elif placement_hash == '469ea6140b15a2afcddcd3f970b12a9697d4814493484be100545cdc7199c758':
        patch = Path(__file__).with_name('m02_9t_single_reset_route.patch')
        expected = 'e864f322790ab8323a34bca407281e1054ad6c9d7d4f600ec11620049e5dec6d'
    else:
        return route_latch(campaign, point, 'DFF_RESET')
    recipe = dict(read(placement)['recipe'], bridgeInputs=[ref(placement), ref(source), ref(patch), ref(Path(__file__))])
    with (base/'reset-bridges.lock').open('a') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        for previous in sorted(base.glob('verified-reset-*/detailed-route.json')):
            if read(previous)['recipe'] == recipe:
                checked_work(previous.parent)
                return previous
        work = Path(mkdtemp(dir=base,prefix='verified-reset-'))
        for kind in ('inv','nand'):
            (work/kind).symlink_to(base/kind,target_is_directory=True)
        for name in ('inputs.json','reference.sp','plan.json','cards.json','preflight.tcl','cell.def'):
            shutil.copyfile(base/name,work/name)
        repaired = work/'repair.def'
        subprocess.run(['patch','--batch','--fuzz=0','-o',repaired,source,patch],check=True)
        if ref(repaired)['sha256'] != expected:
            raise ValueError('RESET routing replay differs from verified wiring')
        commands = [f"read_lef {PLATFORM/'lef/sky130_fd_sc_hd.tlef'}", f"read_lef {work/'inv/inv.lef'}",
                    f"read_lef {work/'nand/nand.lef'}", f"read_def {repaired}",
                    'if {![design_is_routed -verbose]} {error "Unconnected RESET"}',
                    f"write_db {work/'routed.odb'}", f"write_def {work/'routed.def'}",
                    f"drt::check_drc -output_file {work/'route-drc.rpt'}", 'exit']
        (work/'route.tcl').write_text('\n'.join(commands)+'\n')
        prepared = read(base/'prepared.json')
        prepared['refs'] = {str(work/Path(k).name):ref(work/Path(k).name)['sha256'] for k in prepared['refs']}
        prepared['refs'][str(repaired)] = expected
        save(work/'prepared.json',prepared)
        checked_work(work)
        run(work,'route',[str(OR),'-no_init','-exit',str(work/'route.tcl')],60)
        record_route_diagnostics(work)
        bounds = verify(work,OR,run)
        report = work/'route-drc.rpt'
        if bounds['outside'] or report.stat().st_size:
            raise ValueError(f'RESET wiring failed native verification in {work}')
        result = work/'detailed-route.json'
        save(result,dict(recipe=recipe,bounds=ref(work/'wire-bounds.json'),parentRoutes=recipe['parentRoutes'],
                         sourceSha256=recipe['sourceSha256'],plan=ref(work/'plan.json'),database=ref(work/'routed.odb'),
                         drc=ref(report),defFile=ref(work/'routed.def')))
        return result
