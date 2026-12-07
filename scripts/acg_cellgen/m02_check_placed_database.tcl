read_db $::env(M02_PLACED_DATABASE)
set block [ord::get_db_block]
set rows [$block getRows]
set instances [$block getInsts]
if {![llength $rows] || ![llength $instances]} {error "Empty placement"}
check_placement
puts "M02_PLACEMENT_OK [$block getName] [llength $rows] [llength $instances]"
