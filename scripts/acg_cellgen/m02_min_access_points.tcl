# ORFS calls both native routing commands through log_cmd. Preserve its caller scope
# and logging so the receipt records exactly the arguments passed to OpenROAD.
rename ::log_cmd ::m02_access_original_log_cmd
proc ::log_cmd {cmd args} {
    if {$cmd in {pin_access detailed_route}} {
        if {"-min_access_points" in $args} {error "Duplicate minimum access policy"}
        lappend args -min_access_points 2
    }
    tailcall ::m02_access_original_log_cmd $cmd {*}$args
}
