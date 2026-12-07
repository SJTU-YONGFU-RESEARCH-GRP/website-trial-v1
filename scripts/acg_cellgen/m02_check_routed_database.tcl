read_db $::env(M02_ROUTED_DATABASE)
set block [ord::get_db_block]
set wires 0
set victim NULL
foreach net [$block getNets] {
    if {[$net getSigType] ne "SIGNAL" || [$net getWire] eq "NULL"} {continue}
    incr wires
    if {$victim eq "NULL" && [llength [$net getITerms]] >= 2} {set victim $net}
}
if {[info exists ::env(M02_TEST_OPEN_SIGNAL)] && $::env(M02_TEST_OPEN_SIGNAL) eq "1"} {
    if {$victim eq "NULL"} {error "No routed signal with multiple terminals"}
    puts "M02_OPENED_SIGNAL [$victim getName]"
    odb::dbWire_destroy [$victim getWire]
}
puts "M02_WIRED_SIGNALS $wires"
puts "M02_DESIGN_ROUTED [design_is_routed]"
