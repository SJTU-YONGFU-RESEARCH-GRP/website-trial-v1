read_db $::env(M02_PLACED_DB)
set block [ord::get_db_block]
puts "DBU [$block getDbUnitsPerMicron]"
foreach inst [$block getInsts] {
    set master [[$inst getMaster] getName]
    set supplies {}
    foreach pin {VNB VGND} {
        set term [$inst findITerm $pin]
        set net -
        if {$term ne "NULL" && [$term getNet] ne "NULL"} {set net [[$term getNet] getName]}
        lappend supplies $net
    }
    puts [join [list INST [$inst getName] $master [$inst getOrient] {*}[$inst getOrigin] {*}$supplies] "\t"]
}
