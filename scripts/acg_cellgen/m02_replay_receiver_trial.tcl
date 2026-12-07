read_db $::env(M02_TRIAL_DB)
set block [ord::get_db_block]
for {set i 0} {$i < $::env(M02_TRIAL_COUNT)} {incr i} {
  set inst [$block findInst $::env(M02_TRIAL_NAME_$i)]
  if {$inst eq "NULL" || [[$inst getMaster] getName] ne $::env(M02_TRIAL_MASTER_$i) || [$inst getPlacementStatus] ne "PLACED"} {
    error "Receiver differs from the inspected placement"
  }
  lassign [$inst getLocation] x y
  if {$x != $::env(M02_TRIAL_X_$i) || $y != $::env(M02_TRIAL_Y_$i)} {error "Receiver position differs"}
  if {$::env(M02_TRIAL_MOVE)} {$inst setLocation [expr {$x+$::env(M02_TRIAL_DX_$i)}] $y}
}
check_placement
set_routing_layers -signal met1-met4
pin_access -via_in_pin_bottom_layer met2
detailed_route -or_seed 1 -via_in_pin_bottom_layer met2 -droute_end_iter 16 -output_drc native.drc -no_pin_access
write_db routed.odb
