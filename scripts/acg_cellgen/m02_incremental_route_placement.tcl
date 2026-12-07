# Keep already legal cells in place when the native route stage repairs buffers or timing.
rename detailed_placement m02_native_route_placement
proc detailed_placement {args} {
  m02_native_route_placement -incremental {*}$args
  check_placement
  puts "M02_INCREMENTAL_ROUTE_PLACEMENT_LEGAL"
}
puts "M02_INCREMENTAL_ROUTE_PLACEMENT_ENABLED"
