read_liberty $::env(M02_LIBRARY)
read_db $::env(M02_DATABASE)
read_sdc $::env(M02_SDC)
source $::env(M02_RC)
estimate_parasitics -placement
report_check_types -max_slew -max_capacitance -violators -digits 10 > $::env(M02_REPORT)
set pins [open $::env(M02_PINS) r]
set output [open $::env(M02_SLEWS) w]
puts $output "pin\tmaster\tinputRiseNs\tinputFallNs\toutputRiseNs\toutputFallNs"
while {[gets $pins path] >= 0} {
  set inst [file dirname $path]
  set master [get_property [get_cells $inst] ref_name]
  set ip [get_pins "$inst/$::env(M02_INPUT_PIN)"]
  set op [get_pins $path]
  puts $output [join [list $path $master [get_property $ip slew_max_rise] [get_property $ip slew_max_fall] [get_property $op slew_max_rise] [get_property $op slew_max_fall]] "\t"]
}
close $pins
close $output
