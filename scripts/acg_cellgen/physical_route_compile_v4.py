"""Compile immutable ORFS route actions for an explicitly supplied PG checkpoint.

This does not validate upstream CTS/PG provenance or authorize execution. The
caller MUST authenticate that lineage and the complete ORFS environment first.
"""
from pathlib import Path
import physical_continuation_replay_sdc_v3 as sdc
from physical_continuation_sdc_v1 import checked,ref,quote

LOADS={'global': 'load_design 4_cts.odb 4_cts.sdc',
       'detail': 'load_design 5_1_grt.odb 5_1_grt.sdc'}

def prepare(input_checkpoint_ref, route_source_ref, restore_report, stage, output, *, additional_lefs, liberty, buffer):
 checkpoint=checked(input_checkpoint_ref);source=checked(route_source_ref)
 if stage not in LOADS:raise ValueError('unsupported route stage')
 sdc.recheck(restore_report)
 if not isinstance(additional_lefs,list) or not isinstance(buffer,str) or not buffer or any(c in buffer for c in '{}[]$;\n\r'):
  raise ValueError('invalid physical library inputs')
 lef_paths=[checked(r) for r in additional_lefs]; liberty_path=checked(liberty)
 original=source.read_text(); marker=LOADS[stage]
 if original.splitlines().count(marker)!=1:raise ValueError('unexpected pinned route loader')
 if original.splitlines().count('source $::env(SCRIPTS_DIR)/load.tcl')!=1:raise ValueError('unexpected ORFS load source')
 # Existing ORFS helpers/environment stay intact; only its legacy checkpoint and
 # SDC selection are replaced with the authenticated caller checkpoint and the
 # separately bound normalized restoration recipe.
 replacement=('source_env_var_if_exists PLATFORM_TCL\n'
              'read_db '+quote(checkpoint)+'\n'
              +''.join('read_lef '+quote(p)+'\n' for p in lef_paths)
              +'read_liberty '+quote(liberty_path)+'\n'
              +'set acg_route_buf [get_lib_cells '+quote(buffer)+']\n'
              +'if {[llength $acg_route_buf] != 1 || ![get_property $acg_route_buf is_buffer] || [get_property $acg_route_buf dont_use]} {error "selected route buffer is unavailable"}\n'
              +'puts "ACG_ROUTE_BUFFER_READY [get_property $acg_route_buf is_buffer] [get_property $acg_route_buf dont_use]"\n'
              +'source '+quote(checked(restore_report['script']))+'\n'
              +'if {[file exists $::env(PLATFORM_DIR)/derate.tcl]} {source $::env(PLATFORM_DIR)/derate.tcl}\n'
              +'if {[env_var_equals LIB_MODEL CCS]} {set_delay_calculator prima}')
 body=original.replace(marker,replacement,1)
 # Checks execute after route operations as well as in the restore recipe.
 body+='\n'+sdc.units.units_tcl('ACG_STAGE_FINAL')+'\n'+sdc.units.rc_tcl('ACG_STAGE_FINAL')+'\n'
 out=Path(output)
 if not out.is_absolute() or out.exists():raise ValueError('fresh absolute output required')
 out.write_text(body)
 return {'schema':'acg.physical-route-action.v1','stage':stage,'checkpoint':input_checkpoint_ref,
         'routeSource':route_source_ref,'restore':restore_report,'additionalLefs':additional_lefs,
         'liberty':liberty,'selectedBuffer':buffer,'action':ref(out),
         'executionAuthorized':False,'eligibleForFlow':False,'eligibleForPpa':False}
