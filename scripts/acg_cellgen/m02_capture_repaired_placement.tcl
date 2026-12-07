# The diagnostic job owns this results directory. Stop before the expensive legalizer.
proc m02_capture_repaired_placement {args} {
  set file [file join $::env(RESULTS_DIR) m02-repaired.odb]
  write_db ${file}.partial
  file rename ${file}.partial $file
  puts [list M02_REPAIR_CAPTURE [llength [[ord::get_db_block] getInsts]] $::env(CELL_PAD_IN_SITES_DETAIL_PLACEMENT)]
  exit 0
}
if {$::env(M02_REPAIR_ESTIMATE) eq "placement"} {
  set_propagated_clock [all_clocks]
  estimate_parasitics -placement
  if {[env_var_exists_and_non_empty DONT_USE_CELLS]} {
    set_dont_use $::env(DONT_USE_CELLS)
  }
  repair_design_helper
  m02_capture_repaired_placement
} else {
  trace add execution detailed_placement enter m02_capture_repaired_placement
}
