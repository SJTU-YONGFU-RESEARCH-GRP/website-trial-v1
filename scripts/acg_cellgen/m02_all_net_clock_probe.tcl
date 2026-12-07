read_liberty $::env(M02_LIB)
read_db $::env(M02_DB)
read_sdc $::env(M02_SDC)
set_routing_layers -signal met1-met5 -clock met1-met5
global_route -congestion_iterations $::env(M02_ITERATIONS) -allow_congestion -verbose
write_guides $::env(M02_GUIDES)
