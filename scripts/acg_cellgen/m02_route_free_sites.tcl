# Apply suggestions to the existing block so the incremental router observes every move.
set m02_site_worker [file join [file dirname [info script]] m02_route_site_moves.py]
set m02_site_pass 0
rename detailed_placement m02_native_route_placement
proc detailed_placement {args} {
  set path [file join $::env(RESULTS_DIR) m02-pre-placement-[incr ::m02_site_pass].odb]
  set moves ${path}.moves
  if {[file exists $path] || [file exists $moves]} {error "Existing placement checkpoint $path"}
  write_db ${path}.partial
  file rename ${path}.partial $path
  exec env M02_REPAIRED_DB=$path M02_SITE_MOVES=$moves [info nameofexecutable] -no_init -threads 1 -exit -python $::m02_site_worker 2>@1
  set stream [open $moves r]
  try {set lines [split [string trimright [read $stream] "\n"] "\n"]} finally {close $stream}
  set expected [lindex $lines 0]
  if {$expected ne "native"} {
    if {![string is integer -strict $expected] || $expected != [llength $lines]-1} {
      error "Incomplete placement suggestions"
    }
    set block [ord::get_db_block]
    foreach line [lrange $lines 1 end] {
      set fields [split $line "\t"]
      lassign $fields name oldx oldy oldorient x y orient
      set inst [$block findInst $name]
      if {[llength $fields]!=7 || $inst eq "NULL" || [$inst getLocation] ne [list $oldx $oldy] || [$inst getOrient] ne $oldorient} {
        error "Repair placement source differs for $name"
      }
      $inst setOrient $orient
      $inst setLocation $x $y
    }
  }
  puts "M02_ROUTE_SITE_MOVES $expected"
  if {$expected eq "native" || [llength $args] || [catch {check_placement}]} {
    m02_native_route_placement -incremental {*}$args
  }
  check_placement
  puts "M02_INCREMENTAL_ROUTE_PLACEMENT_LEGAL"
}
puts "M02_INCREMENTAL_ROUTE_PLACEMENT_ENABLED"
puts "M02_ROUTE_FREE_SITES_ENABLED"
