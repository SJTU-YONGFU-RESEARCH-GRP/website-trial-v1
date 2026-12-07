# Use the same saved-pin predicate as the snapshot routing hook.
source [file join [file dirname [info script]] m02_detail_snapshots.tcl]
read_db $::env(M02_SNAPSHOT_DATABASE)
puts "M02_CAN_REUSE_ACCESS [m02_saved_detail_access 1]"
