"""Authenticated tap-replay continuation restore. No old-receipt substitution or admission."""
import json, math
from pathlib import Path
import scoped_async_runtime_v1 as scoped
import scoped_async_snapshot_v1 as snapshot
import tap_scoped_activity_v1 as tap_activity
activity = tap_activity
import common_eda_units_v1 as units
import tap_replay_provenance_v5 as provenance
import physical_continuation_sdc_v1 as base
import physical_continuation_sdc_v3 as exports
ref, checked, quote = base.ref, base.checked, base.quote
SCHEMA = 'acg.physical-continuation-replay-sdc.v3'


def helper_sources():
    return [ref(x.__file__) for x in (scoped,snapshot,tap_activity,units,provenance,base,exports)]


def prepare(plan_ref, receipt_ref, branch, expected_clocks, workdir):
    proof = provenance.verify(plan_ref, receipt_ref, branch)
    plan = json.loads(checked(plan_ref).read_text()); units.validate_policy(plan)
    b = plan['branches'][branch]
    policy = plan['commonPolicy']
    actual = json.loads(checked(proof['lineage']).read_text())
    script = checked(actual['script']).read_text()
    reservation = json.loads(checked(actual['reservation']).read_text())
    inputs = dict(ctsPlan=plan_ref, ctsReceipt=receipt_ref, ctsLineage=proof['lineage'],
                  ctsScript=actual['script'], checkpoint=proof['checkpoint'], reservation=actual['reservation'],
                  renderedSdc=b['manifest']['renderedSdc'], setRC=plan['setRC'])
    for value in inputs.values(): checked(value)
    workdir = Path(workdir); workdir.mkdir(parents=True, exist_ok=False)
    execution, rebind = snapshot.execution_manifest(b['manifest'], workdir)
    report = scoped.validate(execution)
    transitions = []
    for key, command, objects in (("inputTransitionNs", "set_input_transition", "[all_inputs]"),
                                  ("clockInputTransitionNs", "set_clock_transition", "[all_clocks]")):
        value = policy[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError("explicit finite positive transition required")
        transitions.append(f"{command} {value} {objects}")
    # Frozen CTS producer brace-quotes these source paths. Do not parse/evaluate
    # arbitrary Tcl or infer a new SDC from its writeback.
    for key in ('renderedSdc', 'setRC'):
        if any(c in inputs[key]['path'] for c in '{}\n\r'):
            raise ValueError("unsupported retained source path")
    prior = ['read_sdc {' + inputs['renderedSdc']['path'] + '}',
             'source {' + inputs['setRC']['path'] + '}'] + transitions
    lines = script.splitlines()
    if any(lines.count(line) != 1 for line in prior) or [lines.index(x) for x in prior] != sorted(lines.index(x) for x in prior):
        raise ValueError("retained CTS constraint recipe differs")
    clocks = {}
    for name, entry in expected_clocks.items():
        if not name or type(entry) is not dict or set(entry) != {"periodNs", "sources"}:
            raise ValueError("explicit clock inventory required")
        period = entry["periodNs"]
        sources = entry["sources"]
        if (type(period) not in (int, float) or not math.isfinite(period) or period <= 0
                or type(sources) is not list or not sources or any(type(x) is not str or not x for x in sources)
                or len(set(sources)) != len(sources)):
            raise ValueError("invalid expected clock")
        clocks[name] = {"periodNs": period, "sources": sorted(sources)}
    if not clocks: raise ValueError("no expected clocks")
    copies = {}
    for key in ("renderedSdc", "setRC"):
        path = workdir / (key + '.tcl')
        path.write_bytes(checked(inputs[key]).read_bytes())
        copies[key] = ref(path)
        if copies[key]['sha256'] != inputs[key]['sha256']: raise ValueError("copy changed")
    body = ['# Restore exact scoped inputs; no prior stage SDC substitution.',
            units.normalize_tcl('ACG_COMMON_BEFORE_RC'),
            'read_sdc ' + quote(copies['renderedSdc']['path']),
            'source ' + quote(copies['setRC']['path']),
            units.units_tcl('ACG_COMMON_AFTER_SOURCE'), units.rc_tcl('ACG_COMMON_AFTER_SOURCE')] + transitions + [
            'if {![llength [all_clocks]]} {error "no clocks after restore"}',
            'set_propagated_clock [all_clocks]', activity.hook(report, reservation),
            'puts "ACG_CLOCK_RESTORE_BEGIN"',
            'foreach clk [all_clocks] {',
            '  if {![get_property $clk is_propagated]} {error "clock not propagated"}',
            '  set srcs {}',
            '  foreach pin [get_property $clk sources] {lappend srcs [get_property $pin full_name]}',
            '  puts [join [list ACG_CLOCK [binary encode hex [get_property $clk full_name]] [get_property $clk period] 1 [binary encode hex [join [lsort $srcs] "\\0"]]] "\\t"]',
            '}', 'puts "ACG_CLOCK_RESTORE_END"', units.units_tcl('ACG_COMMON_FINAL'), units.rc_tcl('ACG_COMMON_FINAL')]
    native = workdir / 'restore.tcl'
    native.write_text('\n'.join(body) + '\n')
    result = dict(schemaVersion=SCHEMA, status="PREPARED_NOT_EXECUTED", inputs=inputs,
                  copies=copies, script=ref(native), expectedClocks=clocks,
                  source=ref(__file__), manifest=execution, originalManifest=b['manifest'], scopedReport=report,
                  replayProof=proof, snapshotRebind=rebind, helperSources=helper_sources(),
                  commonCommandUnits=policy['commandUnits'],
                  nativeRestoreVerified=False, eligibleForFlow=False, eligibleForPpa=False)
    recheck(result)
    return result


def recheck(report):
    if report['schemaVersion'] != SCHEMA or report['source'] != ref(__file__):
        raise ValueError('replay restore schema/source differs')
    for value in list(report['inputs'].values()) + list(report['copies'].values()) + [report['script'],report['source']] + report['helperSources']:
        checked(value)
    if report['helperSources'] != helper_sources():
        raise ValueError('replay restore closure differs')
    proof = provenance.verify(report['inputs']['ctsPlan'], report['inputs']['ctsReceipt'], report['replayProof']['branch'])
    if proof != report['replayProof'] or proof['checkpoint'] != report['inputs']['checkpoint'] or proof['lineage'] != report['inputs']['ctsLineage']:
        raise ValueError('actual replay proof differs')
    plan = json.loads(checked(report['inputs']['ctsPlan']).read_text())
    actual = json.loads(checked(proof['lineage']).read_text())
    original = plan['branches'][proof['branch']]['manifest']
    expected = dict(ctsPlan=proof['plan'], ctsReceipt=proof['receipt'],
                    ctsLineage=proof['lineage'], ctsScript=actual['script'],
                    checkpoint=proof['checkpoint'], reservation=actual['reservation'],
                    renderedSdc=original['renderedSdc'], setRC=plan['setRC'])
    if report['inputs'] != expected:
        raise ValueError('restoration inputs differ from authenticated replay lineage')
    if original != report['originalManifest'] or report['manifest'] != dict(original,activity=dict(original['activity'],policy=report['snapshotRebind']['executionPolicy'])):
        raise ValueError('actual replay manifest differs')
    provenance.validate_rebind(dict(report['scopedReport'],snapshotRebind=report['snapshotRebind']),original,Path(scoped.__file__).parent)
    scoped.recheck(report['manifest'],report['scopedReport'])
    units.validate_policy(plan)
    if report['commonCommandUnits'] != plan['commonPolicy']['commandUnits']:
        raise ValueError('common units declaration differs')
    for key in ('renderedSdc','setRC'):
        if report['copies'][key]['sha256'] != report['inputs'][key]['sha256']:
            raise ValueError('restored source bytes differ')


def verify(text, report):
    recheck(report)
    physical = units.verify(text)
    if text.splitlines().count('ACG_CLOCK_RESTORE_BEGIN') != 1 or text.splitlines().count('ACG_CLOCK_RESTORE_END') != 1:
        raise ValueError("missing/duplicate clock readback")
    start = text.index('ACG_CLOCK_RESTORE_BEGIN')
    end = text.index('ACG_CLOCK_RESTORE_END')
    if end <= start: raise ValueError("clock readback order")
    clocks = {}
    for line in text[start:end].splitlines()[1:]:
        fields = line.split('\t')
        if len(fields) != 5 or fields[0] != 'ACG_CLOCK': raise ValueError("malformed clock readback")
        try:
            name = bytes.fromhex(fields[1]).decode()
            period = float(fields[2])
            sources = sorted(bytes.fromhex(fields[4]).decode().split('\0'))
        except (ValueError, UnicodeError): raise ValueError("invalid clock readback") from None
        expected = report['expectedClocks'].get(name)
        if (name in clocks or expected is None or fields[3] != '1' or not math.isfinite(period)
                or not math.isclose(period, expected['periodNs'], rel_tol=1e-6, abs_tol=0)
                or sources != expected['sources']): raise ValueError("actual clock differs")
        clocks[name] = dict(periodNs=period, sources=sources, propagated=True)
    if set(clocks) != set(report['expectedClocks']): raise ValueError("incomplete clock inventory")
    activity = scoped.readback(text, report['scopedReport'])
    recheck(report)
    return dict(schemaVersion=SCHEMA, status="NATIVE_CONSTRAINT_RESTORE_VERIFIED",
                clocks=clocks, scopedReadback=activity, commandUnitsReadback=physical,
                reservedTapScopeReadback=tap_activity.verify(text,json.loads(checked(report['inputs']['reservation']).read_text())), inputs=report['inputs'], script=report['script'],
                eligibleForFlow=False, eligibleForPpa=False)


def stage_script(report, action_ref, output):
    """Caller loads exact ODB/LEFs/Liberty first; each fresh process restores anew.
    A hash-bound action is followed by unit/RC assertions before acceptance.
    The caller owns fresh artifact readback and physical checks.
    """
    recheck(report); action = checked(action_ref)
    output = Path(output)
    if output.exists():
        raise ValueError('fresh continuation script required')
    text = checked(report['script']).read_text()
    text += '\nsource ' + base.quote(action) + '\n'
    text += units.units_tcl('ACG_STAGE_FINAL') + '\n' + units.rc_tcl('ACG_STAGE_FINAL')
    output.write_text(text)
    return dict(script=ref(output), action=action_ref, restore=report,
                nativeVerified=False, eligibleForFlow=False, eligibleForPpa=False)


def verify_stage(text, stage):
    checked(stage['script']); checked(stage['action'])
    result = verify(text, stage['restore'])
    result['stageFinal'] = dict(unitsSi=units.record(text, 'ACG_STAGE_FINAL_UNITS', units.SCALES),
        roundTrip=units.record(text, 'ACG_STAGE_FINAL_ROUNDTRIP', [1.]*8),
        wireRcSi=units.record(text, 'ACG_STAGE_FINAL_RC', units.WIRE_RC))
    return result


power_export_tcl = exports.power_export_tcl
power_watts = exports.power_watts
