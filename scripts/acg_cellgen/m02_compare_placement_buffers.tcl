read_db $::env(M02_COUNT_DB)
set block [ord::get_db_block]
foreach inst [$block getInsts] {
  set master [[$inst getMaster] getName]
  dict incr counts $master
}
dict for {name count} $counts {puts "master_count $name $count"}
