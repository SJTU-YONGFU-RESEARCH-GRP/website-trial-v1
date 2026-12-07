"""Only exact ledger-backed PG-only reserved taps are outside signal activity.

OpenDB physicalOnly is retained as an observation, not an authority for this
classification. Unknown signal/sequential masters remain rejected by v1 hook.
"""
import re
import scoped_async_runtime_v1 as scoped
import tap_reserved_cts_v2 as replay


def hook(report, reservation):
    script = scoped.hook(report)
    plan = reservation.get('plan')
    if plan is None:
        return script
    master = reservation['actualTapMaster']
    entries = plan['insertions']
    if not entries or len({e['name'] for e in entries}) != len(entries):
        raise ValueError('unique nonempty reserved tap ledger required')
    if any(e['master'] != master['name'] or e['pg'] != master['pg'] or not re.fullmatch(r'acg_reserved_tap_[0-9]+',e['name']) for e in entries) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',master['name']):
        raise ValueError('reserved tap ledger/master differs')
    intro = 'set acg_reserved_scope [dict create]\nset acg_reserved_seen [dict create]\n'
    for entry in entries:
        intro += 'dict set acg_reserved_scope {%s} {%s}\n' % (entry['name'], entry['master'])
    # Exact producer guard checks native geometry, status and supply bindings.
    intro += replay.tap_guard_tcl(plan)
    anchor = 'set acg_actual_counts [dict create]\n'
    old = '  set master [get_property $cell ref_name]\n  if {![dict exists $acg_library_catalog $master]}'
    new = '  set master [get_property $cell ref_name]\n  set acg_reserved_name [get_property $cell full_name]\n  if {[dict exists $acg_reserved_scope $acg_reserved_name]} {\n    set acg_reserved_inst [[ord::get_db_block] findInst $acg_reserved_name]\n    if {$master ne [dict get $acg_reserved_scope $acg_reserved_name] || $acg_reserved_inst eq "NULL" || ![$acg_reserved_inst isFixed] || [[$acg_reserved_inst getMaster] getType] ne "CORE_WELLTAP"} {error "reserved scope tap identity/type differs"}\n    foreach acg_reserved_pin [$acg_reserved_inst getITerms] {\n      if {[$acg_reserved_pin getSigType] ni {POWER GROUND}} {error "reserved scope tap has signal pin"}\n    }\n    if {[dict exists $acg_reserved_seen $acg_reserved_name]} {error "duplicate reserved scope tap"}\n    dict set acg_reserved_seen $acg_reserved_name 1\n    continue\n  }\n  if {![dict exists $acg_library_catalog $master]}'
    end = 'set acg_masters {}\n'
    guard = ('if {[dict size $acg_reserved_seen] != [dict size $acg_reserved_scope]} '
             '{error "reserved scope tap discovery incomplete"}\n'
             'puts "ACG_RESERVED_TAP_SCOPE_EXCLUSIONS [dict size $acg_reserved_seen]"\n')
    if any(script.count(a) != 1 for a in (anchor, old, end)):
        raise ValueError('scoped discovery source preimage differs')
    return script.replace(anchor, intro + anchor).replace(old, new).replace(end, guard + end)


def verify(text, reservation):
    expected = len(reservation['plan']['insertions']) if reservation['plan'] else 0
    rows = [s for s in text.splitlines() if s.startswith('ACG_RESERVED_TAP_SCOPE_EXCLUSIONS ')]
    wanted = ['ACG_RESERVED_TAP_SCOPE_EXCLUSIONS ' + str(expected)] if expected else []
    if rows != wanted:
        raise ValueError('reserved tap scope exclusion readback differs')
    return dict(schemaVersion='acg.reserved-tap-activity-exclusion.v1', count=expected,
                basis='exact reserved instance ledger, CORE_WELLTAP, PG-only terminals, fixed geometry/supply guards')
