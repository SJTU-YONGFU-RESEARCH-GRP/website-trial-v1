"""Additive same-pin activity reset for the pinned OpenSTA implementation.

Power.tcl's public bulk unset re-resolves Pin objects with a growing concat
list. Use exactly its native per-pin operation after the same resolved query.
This changes neither activity policy nor any surrounding generated hook bytes.
"""
OLD = 'unset_power_activity -pins [get_pins -hierarchical *]\n'
NEW = '''if {[llength [info commands sta::unset_power_pin_activity]] != 1} {
  error "pinned native activity-reset API unavailable"
}
if {[info exists acg_activity_reset_v2_pin]} {
  error "activity-reset temporary already exists"
}
foreach acg_activity_reset_v2_pin [get_pins -hierarchical *] {
  sta::unset_power_pin_activity $acg_activity_reset_v2_pin
}
unset -nocomplain acg_activity_reset_v2_pin
'''


def optimize_hook(script):
    """Replace one exact standalone bulk-reset command; reject other shapes."""
    if (not isinstance(script, str) or script.splitlines(keepends=True).count(OLD) != 1
        or script.count(OLD) != 1 or 'acg_activity_reset_v2_pin' in script
        or 'sta::unset_power_pin_activity' in script):
        raise ValueError('scoped activity reset preimage differs')
    return script.replace(OLD, NEW, 1)
