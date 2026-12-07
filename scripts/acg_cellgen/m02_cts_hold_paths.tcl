# ORFS calls this helper after placing the clock tree and estimating wire delays.
# Send the report to the native stage log so even a later timeout retains it.
proc m02_report_pre_repair_hold {command operation} {
  puts "M02_PRE_REPAIR_HOLD_BEGIN"
  if {[catch {
    report_units
    report_checks -path_delay min -group_path_count 5 -unique_paths_to_endpoint \
      -format full_clock_expanded -fields {fanout capacitance slew} -digits 4
  } reason]} {
    puts "M02_PRE_REPAIR_HOLD_ERROR $reason"
  }
  puts "M02_PRE_REPAIR_HOLD_END"
  flush stdout
}
trace add execution ::repair_timing_helper enter ::m02_report_pre_repair_hold
