"""Replay sampled latch metal repairs against their verified native source geometries."""
import fcntl
import shutil
import subprocess
from pathlib import Path
from tempfile import mkdtemp

from m02_7t_latch_assembly_v1 import OR, PLATFORM, checked_work, run
from m02_buffer_placement import checked, load, read, ref, save
from m02_interdigit_latch_source import record_route_diagnostics
from m02_sampled_cell_wire_bounds import verify

ORIGINAL_DEF = 'c85dbe1e91cbb2c0308c7a9646b623a7cf6fc471e5ce3269004307fca5588e62'
REPAIRED_DEF = 'ab601c2603dc96ca844f783a9593832ec56eb5b4f54747fe3411e612d7684544'


def repair_if_available(campaign, point):
    from m02_interdigit_latch_source import prepare
    schematic = load(read(prepare(campaign, point))['inputs']['schematic'])
    nand = schematic['parents']['nand']
    # This metal ownership was checked in the original primitive's LVS database.
    checked(nand['gds'])
    gds_hash = nand['gds']['sha256']
    if gds_hash == 'c78e368b23874ce78b83b527b00dd7397f0d37550d4c41fae081d0c81374c63a':
        original, repaired = ORIGINAL_DEF, REPAIRED_DEF
        patch = Path(__file__).with_name('m02_7t_dual_latch.def.patch')
        lef_patch = patch.with_name('m02_7t_dual_latch.lef.patch')
    elif gds_hash == 'b7e5df322f46386e534e99bb72482f6890dafddbe9ab5c4a2711aa007f14e2e0':
        original = 'f0082f716e9aa201601463741ad2b4ba62f98bb40c962587565994fe3bd36ee6'
        repaired = 'ad43f88a328a5b000ff4bb5d6fcbbea0e14c2c2b632a2d948ccedf2dc75c2732'
        patch = Path(__file__).with_name('m02_9t_single_latch.def.patch')
        lef_patch = None
    else:
        return None
    parent_routes = schematic['parentRoutes']
    base = checked(parent_routes['inv']).parent/'latch-layout'
    if not base.is_dir():
        return None
    with (base/'latch-feedback.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for rejection in sorted(base.glob('attempt-*/rejected-route.json')):
            old = rejection.parent
            rejected = read(rejection)
            recipe = rejected['recipe']
            if (recipe['parentRoutes'] != parent_routes or recipe['sourceSha256'] != schematic['reference']['sha256']
                    or ref(old/'routed.def')['sha256'] != original):
                continue
            checked_work(old)
            if any(ref(Path(tool['path'])) != tool for tool in recipe['tools']):
                continue
            diagnostics = load(rejected['diagnostics'])
            if diagnostics['files']['routed.def'] != ref(old/'routed.def'):
                raise ValueError('Rejected routing database differs from the bridge source')
            recipe = dict(recipe, bridgeInputs=[ref(old/'routed.def'), ref(rejection), ref(old/'nand/nand.lef'), *( [ref(lef_patch)] if lef_patch else [] ), ref(patch), ref(Path(__file__))])
            for result in sorted(old.glob('verified-feedback-*/detailed-route.json')):
                if read(result)['recipe'] == recipe:
                    checked_work(result.parent)
                    stored = read(result)
                    for key in ('bounds','plan','database','drc','defFile'):
                        checked(stored[key])
                    return result
            work = Path(mkdtemp(dir=old, prefix='verified-feedback-'))
            (work/'inv').symlink_to(old/'inv', target_is_directory=True)
            (work/'nand').mkdir()
            native_lef = (old/'nand/nand.lef').resolve(strict=True)
            lef = work/'nand/nand.lef'
            if lef_patch is None:
                if ref(native_lef)['sha256'] != '0469043eec919176a0372e6026d6546b88383b1036ba9a7c17b4d4b4e9e55f2d':
                    raise ValueError('Unexpected NAND abstract for the 9T latch repair')
                shutil.copyfile(native_lef, lef)
            else:
                if ref(native_lef)['sha256'] != 'e0bfb340575a9f0df1f7ff00298d84d7ab68b1fc091e6e2bd706f13128682356':
                    raise ValueError('Unexpected NAND abstract for the 7T feedback repair')
                subprocess.run(['patch','--batch','--fuzz=0','-o',lef,native_lef,lef_patch],check=True)
                if ref(lef)['sha256'] != 'e5acfd3164d85b9ef3cd4aba4b6a7f546dcd7a2a40555e3ee5110af47ea210ea':
                    raise ValueError('Replayed abstract differs from verified B-pin ownership')
            for name in ('inputs.json','reference.sp','plan.json','cards.json','preflight.tcl','cell.def'):
                shutil.copyfile(old/name, work/name)
            fixed = work/'repair.def'
            subprocess.run(['patch','--batch','--fuzz=0','-o',fixed,old/'routed.def',patch],check=True)
            if ref(fixed)['sha256'] != repaired:
                raise ValueError('Metal bridge replay differs from verified geometry')
            commands = [f"read_lef {PLATFORM/'lef/sky130_fd_sc_hd.tlef'}",
                        f"read_lef {work/'inv/inv.lef'}", f"read_lef {work/'nand/nand.lef'}",
                        f"read_def {fixed}", 'if {![design_is_routed -verbose]} {error "Unconnected"}',
                        f"write_db {work/'routed.odb'}", f"write_def {work/'routed.def'}",
                        f"drt::check_drc -output_file {work/'route-drc.rpt'}", 'exit']
            (work/'route.tcl').write_text('\n'.join(commands)+'\n')
            prepared = read(old/'prepared.json')
            prepared['refs'] = {str(work/Path(k).name):ref(work/Path(k).name)['sha256'] for k in prepared['refs']}
            prepared['refs'][str(fixed)] = repaired
            prepared['refs'][str(lef)] = ref(lef)['sha256']
            save(work/'prepared.json',prepared)
            checked_work(work)
            run(work,'route',[str(OR),'-no_init','-exit',str(work/'route.tcl')],60)
            record_route_diagnostics(work)
            bounds = verify(work,OR,run)
            report = work/'route-drc.rpt'
            if bounds['outside'] or report.stat().st_size:
                raise ValueError(f'Corrected latch geometry failed native verification in {work}')
            result = work/'detailed-route.json'
            save(result,dict(recipe=recipe,bounds=ref(work/'wire-bounds.json'),parentRoutes=parent_routes,
                             sourceSha256=schematic['reference']['sha256'],plan=ref(work/'plan.json'),
                             database=ref(work/'routed.odb'),drc=ref(report),defFile=ref(work/'routed.def')))
            return result
    return None
