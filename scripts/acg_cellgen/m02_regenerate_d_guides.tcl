read_liberty $::env(M02_LIB)
read_db -hier $::env(M02_DB)
read_sdc $::env(M02_SDC)
set block [ord::get_db_block]
set count 0
foreach net [$block getNets] {
    foreach guide [$net getGuides] {
        odb::dbGuide_destroy $guide
        incr count
    }
}
if {!$count} {error "Input database has no guides"}
puts "Removed $count prior guide records"
set_routing_layers -signal met1-met5 -clock met3-met5
set_global_routing_layer_adjustment met1-met5 $::env(M02_ADJUST)
pin_access -via_in_pin_bottom_layer met2
set_global_routing_random -seed $::env(M02_SEED)
global_route -congestion_report_file [file join $::env(M02_OUT) congestion.rpt] -congestion_iterations 30 -congestion_report_iter_step 5 -verbose
write_guides [file join $::env(M02_OUT) refreshed.guide]
write_db [file join $::env(M02_OUT) refreshed.odb]
