# Initialize a uniform standard-cell floorplan from its global-placement coordinates.
# Leave the native detailed-placement and reporting stages to the calling flow.
proc m02_seed_detail_place {} {
  set b [ord::get_db_block]
  if {[llength [$b getBlockages]]} {error "unsupported placement blockages"}
  set rows {}
  foreach r [$b getRows] {
    set box [$r getBBox]
    lappend rows [list [$box yMin] [$box xMin] [$box xMax] [$r getOrient] [$r getSite]]
  }
  set rows [lsort -integer -index 0 $rows]
  lassign [lindex $rows 0] bottom left right ori site
  set height [$site getHeight]
  set pitch [$site getWidth]
  set nr [llength $rows]
  for {set i 0} {$i < $nr} {incr i} {
    lassign [lindex $rows $i] y x end orient rowSite
    if {$y != $bottom+$i*$height || $x != $left || $end != $right || $rowSite ne $site || $orient ni {R0 MX}} {
      error "requires regular full-width rows"
    }
    set fixed($i) {}
    set cursor($i) $left
    set orientAt($i) $orient
  }
  set cells {}
  foreach inst [$b getInsts] {
    set m [$inst getMaster]
    set w [$m getWidth]
    if {[$inst isFixed]} {
      set box [$inst getBBox]
      set y [$box yMin]
      set i [expr {($y-$bottom)/$height}]
      if {$i < 0 || $i >= $nr || $y != $bottom+$i*$height || [$box yMax]-$y != $height
          || ([$box xMin]-$left)%$pitch || ([$box xMax]-$left)%$pitch
          || [$box xMin] < $left || [$box xMax] > $right} {error "unsupported fixed geometry"}
      lappend fixed($i) [list [$box xMin] [$box xMax]]
      continue
    }
    if {[$m getSite] ne $site || [$m getHeight] != $height || $w%$pitch} {
      error "unsupported fixed or off-grid cell [$inst getName]"
    }
    lassign [$inst getLocation] x y
    lappend cells [list $x $y [$inst getName] $inst $w]
  }
  for {set i 0} {$i < $nr} {incr i} {
    set start $left
    set gaps($i) {}
    foreach obstacle [lsort -integer -index 0 $fixed($i)] {
      lassign $obstacle lo hi
      if {$lo < $start} {error "overlapping fixed cells"}
      if {$lo > $start} {lappend gaps($i) [list $start $lo]}
      set start $hi
    }
    if {$start < $right} {lappend gaps($i) [list $start $right]}
  }
  set maxMove 0
  set totalMove 0
  foreach cell [lsort -integer -index 0 [lsort -index 2 $cells]] {
    lassign $cell x y name inst w
    set row [expr {min($nr-1,max(0,round(double($y-$bottom)/$height)))}]
    set column [expr {$left+$pitch*round(double($x-$left)/$pitch)}]
    set best -1
    for {set offset 0} {$offset < $nr} {incr offset} {
      if {$best >= 0 && ($offset-1)*$height > $best} break
      set candidates [list [expr {$row+$offset}]]
      if {$offset} {lappend candidates [expr {$row-$offset}]}
      foreach i $candidates {
        if {$i < 0 || $i >= $nr || $cursor($i)+$w > $right} continue
        foreach span $gaps($i) {
          lassign $span lo hi
          set lo [expr {max($lo,$cursor($i))}]
          if {$hi-$lo < $w} continue
          set xx [expr {max($lo,min($column,$hi-$w))}]
          if {$xx-$lo == $pitch} {set xx $lo}
          if {$hi-$xx-$w == $pitch} {
            if {$xx+$pitch-$lo == $pitch} continue
            incr xx $pitch
          }
          set yy [expr {$bottom+$height*$i}]
          set cost [expr {abs($xx-$x)+abs($yy-$y)}]
          if {$best < 0 || $cost < $best} {
            set best $cost
            set chosen $i
            set bestX $xx
            set bestY $yy
          }
          if {$xx >= $column} break
        }
      }
    }
    if {$best < 0} {error "no remaining row span for $name"}
    $inst setOrient $orientAt($chosen)
    $inst setLocation $bestX $bestY
    $inst setPlacementStatus PLACED
    set cursor($chosen) [expr {$bestX+$w}]
    set maxMove [expr {max($maxMove,$best)}]
    incr totalMove $best
  }
  puts "M02_ROW_SEED instances=[llength $cells] dbu_per_um=[$b getDbUnitsPerMicron] total_move_dbu=$totalMove max_move_dbu=$maxMove"
}
m02_seed_detail_place
