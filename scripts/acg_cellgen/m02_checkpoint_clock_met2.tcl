source [file join [file dirname [info script]] m02_paired_full_capacity.tcl]
source [file join [file dirname [info script]] m02_save_pin_access.tcl]
set block [ord::get_db_block]
set tech [[ord::get_db] getTech]
foreach minimum {met3 met2} {
  if {$minimum eq "met2"} {
    log_cmd set_routing_layers -clock met2-met5
  }
  if {[$block getMinLayerForClock] != [[$tech findLayer $minimum] getRoutingLevel] ||
      [$block getMaxLayerForClock] != [[$tech findLayer met5] getRoutingLevel]} {
    error "Unexpected clock routing range, expected $minimum-met5"
  }
  puts "M02_CLOCK_RANGE $minimum-met5"
}
