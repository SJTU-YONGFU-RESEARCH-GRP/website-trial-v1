# Reapply the database's supply rules after the clock tree has inserted cells.
proc m02_reconnect_clock_supplies {} {
  set block [ord::get_db_block]
  set expected [dict create POWER VDD GROUND VSS]
  set supplies {}
  dict for {kind name} $expected {
    set net [$block findNet $name]
    if {$net eq "NULL" || [$net getSigType] ne $kind} {error "Missing $kind net $name"}
    dict set supplies $kind $net
  }
  set missing {}
  set checked 0
  foreach inst [$block getInsts] {
    set kinds {}
    foreach pin [$inst getITerms] {
      set kind [[$pin getMTerm] getSigType]
      if {![dict exists $supplies $kind]} {continue}
      dict set kinds $kind 1
      set wanted [dict get $supplies $kind]
      set net [$pin getNet]
      if {$net eq "NULL"} {
        lappend missing [list $pin $wanted]
      } elseif {$net ne $wanted} {
        error "Wrong $kind net at [$inst getName]/[[$pin getMTerm] getName]"
      }
      incr checked
    }
    if {[dict size $kinds] != 2} {error "Incomplete supply interface at [$inst getName]"}
  }
  if {$checked == 0} {error "Empty supply inventory"}
  global_connect
  foreach item $missing {
    lassign $item pin wanted
    if {[$pin getNet] ne $wanted} {error "Supply remains unbound at [[$pin getInst] getName]/[[$pin getMTerm] getName]"}
  }
  foreach name {VDD VSS} {
    if {[check_power_grid -net $name] ne "1"} {error "Disconnected placed supply $name"}
    puts "M02_GRID_CONNECTED $name 1"
  }
  puts "M02_PG_CHECKED $checked"
  puts "M02_PG_RECONNECTED [llength $missing]"
}
m02_reconnect_clock_supplies
