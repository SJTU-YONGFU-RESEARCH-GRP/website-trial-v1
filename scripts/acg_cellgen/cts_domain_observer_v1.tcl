# Internal structural diagnostic only. STA coordinates are not electrical validation.
# Caller sets ACG_CTS_OBSERVATION before this ordinary POST_CTS_TCL hook.
if {![info exists ::env(ACG_CTS_OBSERVATION)]} {error "missing diagnostic observation path"}
set acg_fd [open $::env(ACG_CTS_OBSERVATION) {WRONLY CREAT EXCL}]
set_cmd_units -time ns -capacitance pF
puts $acg_fd "# schema=acg.cts-domain-observation.v1 slew=ns net_capacitance=F geometry=DBU"
puts $acg_fd "instance\tmaster\tpin\tdirection\tsignalType\tx\ty\torient\tnet\tloads\tslewRise\tslewFall\tpinCap\twireCap\ttotalCap"
if {[llength [info commands sta::cmd_scene]]} {
 set acg_scene [sta::cmd_scene]
} elseif {[llength [info commands sta::cmd_corner]]} {
 set acg_scene [sta::cmd_corner]
} else {error "installed STA scene/corner API unavailable"}
set acg_count 0
foreach acg_inst [[ord::get_db_block] getInsts] {
 set acg_name [$acg_inst getName]
 set acg_master [[$acg_inst getMaster] getName]
 lassign [$acg_inst getLocation] acg_x acg_y
 foreach acg_iterm [$acg_inst getITerms] {
  set acg_mterm [$acg_iterm getMTerm]
  if {[$acg_mterm getSigType] in {POWER GROUND}} {continue}
  set acg_pin [$acg_mterm getName]
  set acg_net [$acg_iterm getNet]
  if {$acg_net eq "NULL"} {set acg_netname "UNCONNECTED"} else {set acg_netname [$acg_net getName]}
  foreach acg_text [list $acg_name $acg_master $acg_pin $acg_netname] {
   if {[regexp {[\t\r\n]} $acg_text]} {error "ambiguous native identifier"}
  }
  set acg_sp [get_pins -quiet [list ${acg_name}/${acg_pin}]]
  if {[llength $acg_sp]!=1} {error "missing actual linked pin ${acg_name}/${acg_pin}"}
  set acg_sr [get_property $acg_sp slew_max_rise]
  set acg_sf [get_property $acg_sp slew_max_fall]
  set acg_loads 0
  set acg_pc UNAVAILABLE; set acg_wc UNAVAILABLE; set acg_tc UNAVAILABLE
  if {$acg_net ne "NULL"} {
   foreach acg_sink [$acg_net getITerms] {
    if {[[$acg_sink getMTerm] getIoType] eq "INPUT"} {incr acg_loads}
   }
   set acg_sn [get_nets -quiet [list $acg_netname]]
   if {[llength $acg_sn]!=1} {error "missing actual linked net $acg_netname"}
   set acg_pc [$acg_sn pin_capacitance $acg_scene max]
   set acg_wc [$acg_sn wire_capacitance $acg_scene max]
   set acg_tc [$acg_sn capacitance $acg_scene max]
  }
  puts $acg_fd [join [list $acg_name $acg_master $acg_pin [$acg_mterm getIoType] [$acg_mterm getSigType] $acg_x $acg_y [$acg_inst getOrient] $acg_netname $acg_loads $acg_sr $acg_sf $acg_pc $acg_wc $acg_tc] "\t"]
  incr acg_count
 }
}
close $acg_fd
if {$acg_count==0} {error "empty actual CTS inventory"}
puts "ACG_CTS_DOMAIN_OBSERVED_PINS=$acg_count"
