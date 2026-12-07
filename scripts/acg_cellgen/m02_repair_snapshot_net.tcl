# Run on a diagnostic database copy in a new output directory.
# Supply M02_SNAPSHOT_DB and M02_SNAPSHOT_OUTPUT in the environment.
if {[info exists ::env(M02_SNAPSHOT_RECHECK)]} {
  set out [file normalize $::env(M02_SNAPSHOT_OUTPUT)]
  read_db -hier $out/candidate.odb
  if {![design_is_routed -verbose]} { error "Reopened design has unrouted nets" }
  drt::check_drc -output_file $out/reopened.drc
  if {![file isfile $out/reopened.drc] || [file size $out/reopened.drc]} {
    error "Reopened database has routing violations"
  }
  exit 0
}
set source_db [file normalize $::env(M02_SNAPSHOT_DB)]
set out [file normalize $::env(M02_SNAPSHOT_OUTPUT)]
if {[file exists $out]} { error "Snapshot output directory already exists" }
file mkdir $out
read_db -hier $source_db
drt::check_drc -output_file $out/before.drc
set input [open $out/before.drc r]
set markers [string trim [read $input]]
close $input
set lines [split $markers "\n"]
if {[llength $lines] != 3 || [lindex $lines 0] ne "violation type: Metal Spacing" ||
    ![regexp {^\s*srcs: net:(\S+)\s*$} [lindex $lines 1] -> name]} {
  error "Expected one spacing marker with one signal net"
}
set net [[ord::get_db_block] findNet $name]
if {$net eq "NULL" || [$net getSigType] ne "SIGNAL" || [$net getWire] eq "NULL"} {
  error "Marker does not identify a routed signal"
}
odb::dbWire_destroy [$net getWire]
detailed_route -verbose 1 -output_drc $out/router.drc
if {![design_is_routed -verbose] || ![file isfile $out/router.drc] || [file size $out/router.drc]} {
  error "Incomplete native route"
}
write_db $out/candidate.odb
set ::env(M02_SNAPSHOT_RECHECK) 1
exec [info nameofexecutable] -no_init -threads 1 -exit [file normalize [info script]] > $out/reopened.log 2>@1
puts "M02_VERIFIED_REPAIRED_NET $name"
