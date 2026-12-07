read_db -hier $::env(M02_REPAIRED_DB)
set block [ord::get_db_block]
set count [llength [$block getInsts]]
set padding $::env(M02_REPAIR_PADDING)
set_placement_padding -global -left $padding -right $padding
set options [list -incremental]
if {$::env(M02_PLACER) eq "diamond"} {
  lappend options -use_diamond_legalizer
}
detailed_placement {*}$options
check_placement -verbose
puts [list M02_REPAIR_LEGAL $count [llength [$block getInsts]]]
