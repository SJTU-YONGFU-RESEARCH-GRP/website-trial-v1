read_db $::env(M02_POLICY_DATABASE)
set instances [[ord::get_db_block] getInsts]
set counts [dict create]
foreach instance $instances {
    dict incr counts [[$instance getMaster] getName]
}
foreach name [lsort [dict keys $counts]] {
    puts "M02_PLACED $name [dict get $counts $name]"
}
puts "M02_TOTAL [llength $instances]"
