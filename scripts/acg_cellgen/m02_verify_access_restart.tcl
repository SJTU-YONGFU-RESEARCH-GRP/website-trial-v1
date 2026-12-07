# Run once continuously, then in a fresh OpenROAD process from the saved DB.
if {$::env(M02_MODE) eq "continuous"} {
  read_lef $::env(M02_TECH)
  read_lef $::env(M02_CELLS)
  read_def $::env(M02_DEF)
  proc log_cmd {args} {uplevel 1 $args}
  source [file join [file dirname [info script]] m02_save_pin_access.tcl]
  log_cmd pin_access -via_in_pin_bottom_layer met2
} elseif {$::env(M02_MODE) eq "restored"} {
  read_db $::env(M02_PIN_ACCESS_OUTPUT)
} else {
  error "Unknown test mode"
}
set points {}
foreach ap [[ord::get_db_block] getAccessPoints] {
  lappend points [list [$ap getId] [[$ap getLayer] getName] [$ap getPoint]]
}
if {![llength $points]} {error "Empty access inventory"}
set inventory [open "$::env(M02_OUT)/$::env(M02_MODE).points" w]
puts $inventory [lsort -integer -index 0 $points]
close $inventory
set_routing_layers -signal met1-met5 -clock met3-met5
global_route
write_guides "$::env(M02_OUT)/$::env(M02_MODE).guide"
detailed_route -no_pin_access -via_in_pin_bottom_layer met2 -output_drc "$::env(M02_OUT)/$::env(M02_MODE).drc"
if {![design_is_routed]} {error "Probe signal is unrouted"}
write_def "$::env(M02_OUT)/$::env(M02_MODE).def"
