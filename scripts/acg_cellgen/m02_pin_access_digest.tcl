proc m02_hash_saved_access {invocation code result operation} {
  set target $::env(M02_PIN_ACCESS_OUTPUT)
  if {$code == 0 && [file isfile $target]} {
    puts "M02_PIN_ACCESS_SHA256 [string range [exec sha256sum -- $target] 0 63]"
    flush stdout
    trace remove execution m02_save_pin_access leave m02_hash_saved_access
  }
}
trace add execution m02_save_pin_access leave m02_hash_saved_access
