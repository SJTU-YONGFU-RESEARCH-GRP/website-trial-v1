# Use the same ORFS design loader and constraints as global routing.
source $::env(SCRIPTS_DIR)/load.tcl
erase_non_stage_variables grt
load_design m02_saved_access.odb 4_cts.sdc
source $::env(M02_PROBE_RAILS)
if {$::env(M02_PROBE_POLICY) eq "full"} {
  source $::env(M02_PROBE_CAPACITY)
}
set count [llength [[ord::get_db_block] getAccessPoints]]
if {$count <= 0} {error "Empty saved pin-access database"}
puts "M02_CAPACITY_ACCESS $count"
log_cmd set_global_routing_random -seed $::env(GRT_SEED)
# One pass measures the response to the policy; finish without any design repair.
set status [catch {log_cmd global_route -congestion_iterations 1 -congestion_report_iter_step 1 -verbose -congestion_report_file $::env(M02_PROBE_REPORT)} detail]
if {$status && ![string match "*GRT-0116*" $detail]} {error $detail}
puts "M02_CAPACITY_PASS_END $status"
