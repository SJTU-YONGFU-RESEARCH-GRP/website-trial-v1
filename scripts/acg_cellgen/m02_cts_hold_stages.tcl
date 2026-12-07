source [file join [file dirname [info script]] m02_cts_hold_paths.tcl]

# Observe the built tree once, before detailed placement moves its buffers.
proc m02_report_built_tree {command operation} {
  trace remove execution ::detailed_placement enter ::m02_report_built_tree
  puts "M02_BUILT_TREE_HOLD_BEGIN"
  if {[catch {
    report_units
    report_checks -path_delay min -group_path_count 5 -unique_paths_to_endpoint \
      -format full_clock_expanded -fields {fanout capacitance slew} -digits 4
    report_wns -min -digits 4
    report_tns -min -digits 4
    report_wns -max -digits 4
    report_tns -max -digits 4
  } reason]} {
    puts "M02_BUILT_TREE_HOLD_ERROR $reason"
  }
  puts "M02_BUILT_TREE_HOLD_END"
  flush stdout
}
trace add execution ::detailed_placement enter ::m02_report_built_tree
