# Read back the Ibex primary clock and the routed-flow CTS branches from a saved ODB.
read_db $::env(M02_CLOCK_DATABASE)
check_placement
set block [ord::get_db_block]
set root [$block findBTerm clk_i]
if {$root eq "NULL" || [$root getNet] eq "NULL"} {error "Missing Ibex clk_i connection"}
set root_net [$root getNet]
if {[$root_net getSigType] ne "CLOCK" || ![llength [$root_net getITerms]]} {
    error "Primary clock does not reach an instance"
}
set branches 0
set sinks 0
foreach net [$block getNets] {
    if {![string match clknet* [$net getName]] || [$net getSigType] ne "CLOCK"} {continue}
    set drivers 0
    set loads 0
    foreach pin [$net getITerms] {
        switch [[$pin getMTerm] getIoType] {
            OUTPUT {incr drivers}
            INPUT {incr loads}
        }
    }
    if {$drivers != 1 || $loads < 1} {error "Invalid clock branch [$net getName]"}
    incr branches
    incr sinks $loads
}
if {$branches == 0} {error "No driven CTS branches found"}
puts "M02_CLOCK_INSTANCES [llength [$block getInsts]]"
puts "M02_CLOCK_BRANCHES $branches"
puts "M02_CLOCK_LOAD_PINS $sinks"
exit
