read_db -hier $::env(M02_ROUTED_DATABASE)
set wires 0
foreach net [[ord::get_db_block] getNets] {
    if {[$net getSigType] eq "SIGNAL" && [$net getWire] ne "NULL"} {incr wires}
}
puts "M02_FINAL_CONNECTIVITY [design_is_routed] $wires"
drt::check_drc -output_file $::env(M02_ROUTE_MARKERS)
