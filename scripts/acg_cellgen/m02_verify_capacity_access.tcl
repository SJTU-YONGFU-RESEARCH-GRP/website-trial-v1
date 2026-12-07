# Insert the same platform capacity policy immediately after loading this small design.
proc m02_test_capacity {command code result op} {
  if {$code} {return}
  uplevel #0 [list source $::env(M02_FASTROUTE)]
  if {$::env(M02_POLICY) eq "full"} {
    uplevel #0 [list source $::env(M02_CAPACITY)]
  }
  puts "M02_CAPACITY_APPLIED $::env(M02_POLICY)"
}
proc m02_record_pre_route {command operation} {
  write_db [file join $::env(M02_OUT) pre-route.odb]
}
trace add execution global_route enter m02_record_pre_route
proc log_cmd {args} {uplevel 1 $args}
if {$::env(M02_MODE) eq "restored"} {
  trace add execution read_db leave m02_test_capacity
} else {
  trace add execution read_def leave m02_test_capacity
}
source $::env(M02_RESTART_PROBE)
