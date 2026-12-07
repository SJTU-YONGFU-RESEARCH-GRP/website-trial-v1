read_db $::env(M02_SOURCE_DB)
set block [ord::get_db_block]
set target [$block findNet $::env(M02_NET)]
if {$target eq "NULL" || ![llength [$target getGuides]]} {error "Missing guided target"}
lassign $::env(M02_MARKER_BOUNDS) left bottom right top
set keep [dict create [$target getName] 1]
if {$::env(M02_KEEP_GUIDED_NEIGHBORS)} {
    write_guides source.guide
    set channel [open source.guide r]
    while {[gets $channel line] >= 0} {
        set line [string trim $line]
        if {$line in {"" "(" ")"}} {continue}
        if {[llength $line] == 1} {set current $line; continue}
        lassign $line x1 y1 x2 y2 layer
        if {$layer in $::env(M02_MARKER_LAYERS) && $x1 <= $right && $x2 >= $left &&
            $y1 <= $top && $y2 >= $bottom} {dict set keep $current 1}
    }
    close $channel
}
set endpoints [dict create]
dict for {name unused} $keep {
    set net [$block findNet $name]
    foreach term [$net getITerms] {dict set endpoints [[$term getInst] getName] 1}
    puts "M02_SIGNAL $name [llength [$net getITerms]] [llength [$net getBTerms]] [llength [$net getGuides]]"
}
foreach term [$target getITerms] {
    set inst [$term getInst]
    set box [$inst getBBox]
    set left [expr {min($left,[$box xMin])}]
    set bottom [expr {min($bottom,[$box yMin])}]
    set right [expr {max($right,[$box xMax])}]
    set top [expr {max($top,[$box yMax])}]
    puts "M02_ENDPOINT [$inst getName] [[$term getMTerm] getName]"
}
set margin [expr {10*[$block getDbUnitsPerMicron]}]
foreach net [$block getNets] {
    if {![dict exists $keep [$net getName]] && [$net getSigType] ni {POWER GROUND}} {odb::dbNet_destroy $net}
}
foreach inst [$block getInsts] {
    if {[dict exists $endpoints [$inst getName]]} {continue}
    set box [$inst getBBox]
    if {[$box xMax] < $left-$margin || [$box xMin] > $right+$margin ||
        [$box yMax] < $bottom-$margin || [$box yMin] > $top+$margin} {odb::dbInst_destroy $inst}
}
puts "M02_EXTRACT [llength [$block getInsts]] [llength [$target getITerms]] [llength [$target getGuides]]"
detailed_route -output_drc route.drc -or_seed $::env(M02_SEED) -via_in_pin_bottom_layer met2 -droute_end_iter $::env(M02_ITERATIONS)
if {[$target getWire] eq "NULL"} {error "Target wire missing"}
write_db routed.odb
