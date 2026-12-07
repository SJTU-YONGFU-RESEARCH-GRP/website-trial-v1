# Inspect the loaded database before the first pass. Antenna repair may add pins later.
proc m02_saved_detail_access {{summarize 0}} {
  set missing_by_pin [dict create]
  set missing_ports 0
  set block [ord::get_db_block]
  set terms 0
  set ports 0
  set missing 0
  foreach inst [$block getInsts] {
    foreach pin [$inst getITerms] {
      if {[$pin getNet] eq "NULL" || [[$pin getMTerm] getSigType] in {POWER GROUND}} {continue}
      incr terms
      if {![llength [$pin getPrefAccessPoints]]} {
        incr missing
        if {$summarize} {
          set key [list [[$inst getMaster] getName] [[$pin getMTerm] getName]]
          dict incr missing_by_pin $key
          if {[dict get $missing_by_pin $key] <= 3} {
            set net [$pin getNet]
            puts "M02_MISSING_INSTANCE [join $key " "] [$inst getName] [$net getName] [llength [$net getITerms]] [llength [$net getBTerms]]"
          }
        } else {
          puts "M02_MISSING_ACCESS [$inst getName]/[[$pin getMTerm] getName]"
        }
      }
    }
  }
  foreach term [$block getBTerms] {
    set net [$term getNet]
    if {$net eq "NULL" || [$net getSigType] in {POWER GROUND}} {continue}
    set pins [$term getBPins]
    if {![llength $pins]} {incr missing; incr missing_ports}
    foreach pin $pins {
      incr ports
      if {![llength [$pin getAccessPoints]]} {incr missing; incr missing_ports}
    }
  }
  if {$summarize} {
    dict for {key count} $missing_by_pin {
      lassign $key master pin
      puts "M02_MISSING_PIN_CLASS $master $pin $count"
    }
    puts "M02_MISSING_PORTS $missing_ports"
  }
  puts "M02_DETAIL_ACCESS $terms $ports $missing"
  return [expr {$terms > 0 && $missing == 0}]
}

# Split pin access only for route options whose effect on that stage is known.
proc m02_checkpoint_pin_access {folder route_args} {
  set access_args {}
  while {[llength $route_args]} {
    set key [lindex $route_args 0]
    if {[llength $route_args] < 2} {return 0}
    set value [lindex $route_args 1]
    set route_args [lrange $route_args 2 end]
    if {$key in {-db_process_node -bottom_routing_layer -top_routing_layer
                 -via_access_layer -via_in_pin_bottom_layer -via_in_pin_top_layer
                 -min_access_points -verbose}} {
      lappend access_args $key $value
    } elseif {$key ni {-output_maze -output_drc -output_guide_coverage -drc_report_iter_step
                       -droute_end_iter -or_seed -or_k}} {
      return 0
    }
  }
  pin_access {*}$access_args
  if {![m02_saved_detail_access]} {return 0}
  set path [file join $folder pin_access.odb]
  write_db ${path}.tmp
  file rename ${path}.tmp $path
  puts "M02_PIN_ACCESS_CHECKPOINT $path"
  return 1
}

set ::m02_hook_mode [file tail [info script]]
set ::m02_detail_pass 0
rename detailed_route m02_native_snapshot_route
proc detailed_route {args} {
  incr ::m02_detail_pass
  set folder [file join $::env(RESULTS_DIR) snapshots pass-$::m02_detail_pass]
  file mkdir $folder
  set diagnostics [expr {$::m02_hook_mode eq "m02_detail_snapshots.tcl"}]
  if {$diagnostics} {
    detailed_route_debug -snapshot_dir $folder
    set_debug_level DRT snapshot 1
    puts "M02_DETAIL_SNAPSHOTS $folder"
  }
  if {$::m02_detail_pass == 1} {
    if {$::m02_hook_mode eq "m02_capture_access.tcl" ||
        ([info exists ::m02_force_snapshot_access] && $::m02_force_snapshot_access)} {
      # Existing access points may have been computed under another policy.
      set skip_access [m02_checkpoint_pin_access $folder $args]
    } else {
      set covered [m02_saved_detail_access]
      if {$::m02_hook_mode eq "m02_resume_access.tcl" && !$covered} {
        error "Restored pin access is incomplete"
      }
      set skip_access [expr {$covered ? ($diagnostics || $::m02_hook_mode eq "m02_resume_access.tcl") :
                             [m02_checkpoint_pin_access $folder $args]}]
    }
    if {$skip_access} {
      lappend args -no_pin_access
    }
  }
  puts "M02_SNAPSHOT_ROUTE_ARGS $args"
  m02_native_snapshot_route {*}$args
}
