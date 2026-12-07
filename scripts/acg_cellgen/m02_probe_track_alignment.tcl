# Probe a saved single-height row layout in memory. Positions are in database units.
read_db $::env(M02_CTS)
check_placement
set block [ord::get_db_block]
set trackPitch 0
foreach grid [$block getTrackGrids] {
  if {[[$grid getTechLayer] getName] eq "met2"} {
    if {[$grid getNumGridPatternsX] != 1} {error "Expected one met2 X grid"}
    lassign [$grid getGridPatternX 0] start count trackPitch
  }
}
if {$trackPitch <= 0} {error "Missing met2 X grid"}
set origins {}
foreach row [$block getRows] {
  set box [$row getBBox]
  set y [$box yMin]
  if {[dict exists $origins $y]} {error "Expected full-width rows"}
  dict set origins $y [$box xMin]
  set right($y) [$box xMax]
  set spacing($y) [$row getSpacing]
}
foreach inst [$block getInsts] {
  set box [$inst getBBox]
  set y [$box yMin]
  lappend cells($y) [list [$box xMin] $inst [expr {[$box xMax]-[$box xMin]}]]
}
set moves {}
foreach y [array names cells] {
  set left [dict get $origins $y]
  set site $spacing($y)
  set pitch $site
  while {$pitch % $trackPitch} {incr pitch $site}
  set ordered [lsort -integer -index 0 $cells($y)]
  # A backward pass reserves enough space for all later cells in their original order.
  set edge $right($y)
  foreach entry [lreverse $ordered] {
    lassign $entry x inst width
    if {[$inst isFixed]} {
      set edge $x
      continue
    }
    set last [expr {$left+$pitch*int(floor(double($edge-$width-$left)/$pitch))}]
    if {$edge-$last-$width == $site} {incr last -$pitch}
    set limit($inst) $last
    set edge $last
  }
  set edge $left
  foreach entry $ordered {
    lassign $entry x inst width
    if {[$inst isFixed]} {
      if {$edge>$x} {error "Overlap at fixed instance"}
      set edge [expr {$x+$width}]
      lappend moves 0
      continue
    }
    set first [expr {$left+$pitch*int(ceil(double($edge-$left)/$pitch))}]
    if {$first-$edge == $site} {incr first $pitch}
    if {$first>$limit($inst)} {error "Row cannot accommodate aligned instances"}
    set at [expr {max($first,min($limit($inst),$left+$pitch*round(double($x-$left)/$pitch)))}]
    $inst setLocation $at $y
    lappend moves [expr {abs($at-$x)}]
    set edge [expr {$at+$width}]
  }
}
check_placement
set moves [lsort -integer $moves]
set sum 0
foreach distance $moves {incr sum $distance}
puts "M02_ALIGNMENT instances=[llength $moves] total=$sum p95=[lindex $moves [expr {int(ceil(0.95*[llength $moves]))-1}]] max=[lindex $moves end] dbuPerMicron=[$block getDbUnitsPerMicron]"
if {[file exists $::env(M02_PROBE_OUTPUT)]} {error "Output already exists"}
write_db $::env(M02_PROBE_OUTPUT)
exit
