# Replay only the native router's recorded NDR removals on the saved input.
set block [ord::get_db_block]
set channel [open $::env(M02_ROUTE_LOG) r]
set selected {}
while {[gets $channel line] >= 0} {
  if {[regexp {^\[WARNING GRT-0273\] Disabled NDR \(to reduce congestion\) for net: (\S+)$} $line -> name]} {
    dict set selected $name 1
  }
}
close $channel
if {![dict size $selected]} {error "No native NDR removal found"}
proc inventory {block} {
  set result {}
  foreach net [$block getNets] {
    set rule [$net getNonDefaultRule]
    if {$rule ne "NULL"} {dict set result [$net getName] [$rule getName]}
  }
  return $result
}
set expected [inventory $block]
puts "Initial rule assignments [dict size $expected]"
foreach name [dict keys $selected] {
  set rule [dict get $expected $name]
  if {![regexp {^CTS_NDR_[0-9]+$} $rule]} {error "Unexpected rule $rule on $name"}
  set net [$block findNet $name]
  puts "Removed $rule from $name ([$net getSigType])"
  $net setNonDefaultRule NULL
  dict unset expected $name
}
set actual [inventory $block]
if {$actual ne $expected} {error "Unexpected change in remaining assignments"}
puts "Verified [dict size $selected] removals and [dict size $actual] remaining assignments"
