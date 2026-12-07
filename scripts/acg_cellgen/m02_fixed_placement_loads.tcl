read_liberty $::env(M02_LIBRARY)
read_db $::env(M02_DATABASE)
read_sdc $::env(M02_SDC)
source $::env(M02_RC)
estimate_parasitics -placement
puts "placement_probe [sta::max_capacitance_check_limit] [sta::max_capacitance_check_slack]"
report_check_types -max_capacitance -violators -digits 10 > $::env(M02_REPORT)
