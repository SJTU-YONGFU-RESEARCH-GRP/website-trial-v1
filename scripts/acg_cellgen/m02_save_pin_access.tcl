# Capture the first successful, policy-matched access pass before global routing.
proc m02_save_pin_access {command code result operation} {
  if {$code != 0 || [lrange $command 1 end] ne {pin_access -via_in_pin_bottom_layer met2}} {
    return
  }
  trace remove execution log_cmd leave m02_save_pin_access
  set target $::env(M02_PIN_ACCESS_OUTPUT)
  set temporary [file tempfile temporary_path [file join [file dirname $target] .pin-access-XXXXXX]]
  close $temporary
  try {
    write_db $temporary_path
    if {[file size $temporary_path] == 0} {error "Empty pin access database"}
    file rename $temporary_path $target
    puts "M02_PIN_ACCESS_SAVED $target"
  } finally {
    file delete $temporary_path
  }
}
trace add execution log_cmd leave m02_save_pin_access
