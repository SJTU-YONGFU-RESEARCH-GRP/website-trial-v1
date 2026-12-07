read_db $::env(M02_PLACED_DB)
set block [ord::get_db_block]
puts "DBU [$block getDbUnitsPerMicron]"
foreach inst [$block getInsts] {
    set master [[$inst getMaster] getName]
    if {$master ni {sky130_fd_sc_hd__tapvpwrvgnd_1 sky130_fd_sc_hd__a2111o_1 sky130_fd_sc_hd__a2111oi_1}} {continue}
    set box [$inst getBBox]
    puts [join [list CELL $master [$inst getName] [$inst getOrient] [$box xMin] [$box yMin] [$box xMax] [$box yMax]]]
}
