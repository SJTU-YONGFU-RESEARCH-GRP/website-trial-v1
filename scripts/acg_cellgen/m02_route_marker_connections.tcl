read_db $::env(M02_MARKER_DATABASE)
set block [ord::get_db_block]
set pin_nets [split $::env(M02_PIN_NET) "\n"]
foreach source [split $::env(M02_MARKER_SOURCES) "\n"] {
    if {$source eq ""} {continue}
    set separator [string first : $source]
    set kind [string range $source 0 [expr {$separator - 1}]]
    set name [string range $source [expr {$separator + 1}] end]
    if {$kind eq "net"} {
        set net [$block findNet $name]
        if {$net eq "NULL"} {continue}
        puts "M02_FOUND\t$source"
        set counts {}
        set examples {}
        set index [lsearch -exact $pin_nets $source]
        if {$index >= 0} {
            set file "$::env(M02_PIN_SHAPES)-$index"
            set shapes [open $file w]
            puts $shapes [$block getDbUnitsPerMicron]
            set points [open "$file.access" w]
        }
        foreach term [$net getITerms] {
            set inst [$term getInst]
            set key [list [[$inst getMaster] getName] [[$term getMTerm] getName]]
            if {$index >= 0} {
                lassign $key master pin
                lassign [$inst getOrigin] ox oy
                set preferred [$term getPrefAccessPoints]
                puts $points [join [list TERM $master $pin [$inst getName] [llength $preferred]] "\t"]
                foreach ap $preferred {
                    # The stored point already includes orientation. The router adds the instance origin.
                    lassign [$ap getPoint] px py
                    puts $points [join [list AP [[$ap getLayer] getName] [expr {$px+$ox}] [expr {$py+$oy}]] "\t"]
                }
                foreach geom [$term getGeometries] {
                    lassign $geom layer box
                    lassign $key master pin
                    puts $shapes [join [list [$layer getName] [$box xMin] [$box yMin] [$box xMax] [$box yMax] $master $pin [$inst getName]] "\t"]
                }
            }
            dict incr counts $key
            if {![dict exists $examples $key]} {dict set examples $key [$inst getName]}
        }
        if {$index >= 0} {
            close $shapes
            close $points
        }
        dict for {key count} $counts {
            lassign $key master pin
            puts [join [list M02_TERM $source $master $pin $count [dict get $examples $key]] "\t"]
        }
    } elseif {$kind eq "inst"} {
        set inst [$block findInst $name]
        if {$inst ne "NULL"} {
            puts "M02_FOUND\t$source"
            puts "M02_INST\t$source\t[[$inst getMaster] getName]"
        }
    }
}
