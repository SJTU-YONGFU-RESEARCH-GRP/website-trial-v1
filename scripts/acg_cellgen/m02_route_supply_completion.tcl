# Single-domain Ibex libraries use VDD/VSS or VPWR/VGND as primary supply pins.
proc m02_complete_primary_supplies {} {
    set block [ord::get_db_block]
    set pending {}
    set total 0
    foreach {rail type} {VDD POWER VSS GROUND} {
        set n [$block findNet $rail]
        if {$n eq "NULL" || [$n getSigType] ne $type} {error "Missing $type net $rail"}
        set nets($type) $n
    }
    foreach inst [$block getInsts] {
        foreach {pin type} {VDD POWER VSS GROUND VPWR POWER VGND GROUND} {
            set term [$inst findITerm $pin]
            if {$term eq "NULL"} {continue}
            if {[[$term getMTerm] getSigType] ne $type} {error "Wrong type for [$inst getName]/$pin"}
            incr total
            set current [$term getNet]
            if {$current eq "NULL"} {
                lappend pending [list $term $nets($type)]
            } elseif {$current ne $nets($type)} {error "Unexpected supply on [$inst getName]/$pin"}
        }
    }
    if {!$total} {error "No primary supply pins found"}
    foreach pair $pending {
        lassign $pair term net
        $term connect $net
        if {[$term getNet] ne $net} {error "Primary supply connection failed"}
    }
    puts "M02_PRIMARY_SUPPLIES $total [llength $pending]"
}
m02_complete_primary_supplies
