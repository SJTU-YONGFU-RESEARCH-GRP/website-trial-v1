# Change only CTS clock-rule assignments, or restore them in a fresh process.
read_db $::env(M02_CTS)
set block [ord::get_db_block]
set mode $::env(M02_CLOCK_MODE)
set inventory $::env(M02_CLOCK_INVENTORY)
if {[file exists $::env(M02_PROBE_OUTPUT)]} {error "Output already exists"}
if {$mode eq "standard"} {
  set rows {}
  foreach net [$block getNets] {
    set rule [$net getNonDefaultRule]
    if {[$net getSigType] ne "CLOCK" || $rule eq "NULL"} {continue}
    set name [$rule getName]
    if {![regexp {^CTS_NDR_[0-9]+$} $name]} {continue}
    lappend rows [list [$net getName] $name]
    $net setNonDefaultRule NULL
    if {[$net getNonDefaultRule] ne "NULL"} {error "Clock retained its non-default rule"}
  }
  set file [open $inventory {WRONLY CREAT EXCL}]
  foreach row [lsort $rows] {puts $file $row}
  close $file
} elseif {$mode eq "restore"} {
  set file [open $inventory r]
  set rows [split [string trimright [read $file] "\n"] "\n"]
  close $file
  foreach row $rows {
    if {$row eq ""} {continue}
    lassign $row name ruleName
    set net [$block findNet $name]
    set rule [$block findNonDefaultRule $ruleName]
    if {$net eq "NULL" || $rule eq "NULL" || [$net getSigType] ne "CLOCK"
        || [$net getNonDefaultRule] ne "NULL"} {error "Unexpected clock-rule restore input: $name"}
    $net setNonDefaultRule $rule
    if {[[$net getNonDefaultRule] getName] ne $ruleName} {error "Failed to restore clock rule"}
  }
} else {
  error "Unknown clock rule mode"
}
write_db $::env(M02_PROBE_OUTPUT)
