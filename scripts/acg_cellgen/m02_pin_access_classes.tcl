# Reconstruct the router's DRT-0164 grouping on a saved placement database.
read_db $::env(M02_CTS)
set block [ord::get_db_block]
set tracks {}
foreach grid [$block getTrackGrids] {
    set layer [$grid getTechLayer]
    set vertical [expr {[$layer getDirection] eq "VERTICAL"}]
    set axis [expr {$vertical ? "X" : "Y"}]
    for {set i 0} {$i < [$grid getNumGridPatterns$axis]} {incr i} {
        lassign [$grid getGridPattern$axis $i] start count pitch
        lappend tracks [list [$layer getRoutingLevel] $vertical $pitch]
    }
}
foreach inst [$block getInsts] {
    set master [$inst getMaster]
    set name [$master getName]
    if {![info exists active($name)]} {
        set low 1000
        set high 0
        foreach term [$master getMTerms] {
            foreach pin [$term getMPins] {
                foreach shape [$pin getGeometry] {
                    set layer [$shape getTechLayer]
                    if {$layer eq "NULL" || [$layer getRoutingLevel] == 0} {continue}
                    set level [$layer getRoutingLevel]
                    set low [expr {min($low,$level)}]
                    set high [expr {max($high,$level)}]
                }
            }
        }
        set active($name) {}
        foreach track $tracks {
            lassign $track level vertical pitch
            if {$low <= $level && $level <= $high+1} {lappend active($name) $track}
        }
    }
    lassign [$inst getOrigin] x y
    set key [list [$inst getOrient]]
    set xkey $key
    set ykey $key
    foreach track $active($name) {
        lassign $track level vertical pitch
        set offset [expr {($vertical ? $x : $y) % $pitch}]
        lappend key $offset
        if {$vertical} {lappend xkey $offset} else {lappend ykey $offset}
    }
    dict set classes($name) $key 1
    dict set xclasses($name) $xkey 1
    dict set yclasses($name) $ykey 1
    dict set orientations($name) [$inst getOrient] 1
    incr instances($name)
}
foreach name [lsort [array names classes]] {
    puts "M02_PA_CLASS $name $instances($name) [dict size $classes($name)] [dict size $xclasses($name)] [dict size $yclasses($name)] [dict size $orientations($name)]"
}
