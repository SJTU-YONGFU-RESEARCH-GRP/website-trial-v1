# Run on a standalone OpenROAD process. The optional control only changes its in-memory database.
read_db $::env(M02_GRID_DB)
set block [ord::get_db_block]
set cut $::env(M02_GRID_FAULT_NET)
if {$cut ne "" && $cut ni {VDD VSS}} {error "Unknown test net $cut"}
foreach name {VDD VSS} {
  set net [$block findNet $name]
  if {$net eq "NULL" || ![llength [$net getBTerms]]} {error "Missing supply or supply terminal $name"}
  if {$name eq $cut} {
    set removed 0
    foreach wire [$net getSWires] {
      foreach shape [$wire getWires] {
        if {[$shape isVia]} {
          odb::dbSBox_destroy $shape
          incr removed
        }
      }
    }
    if {!$removed} {error "No cross-layer vias removed for control"}
    puts "M02_GRID_REMOVED $name $removed"
  }
}
foreach name {VDD VSS} {
  set errorFile [file join $::env(M02_GRID_OUTPUT) "$name.errors"]
  set caught [catch {check_power_grid -net $name -error_file $errorFile} connected]
  if {$name eq $cut} {
    if {!(($caught && $connected eq "PSM-0069") || (!$caught && $connected eq "0")) || ![file exists $errorFile] || [file size $errorFile]==0} {
      error "Expected disconnected shapes on $name, got $connected"
    }
    set connected 0
  } elseif {$caught || $connected ne "1"} {error "Power grid failed on $name: $connected"}
  puts "M02_GRID_CONNECTED $name $connected"
}
