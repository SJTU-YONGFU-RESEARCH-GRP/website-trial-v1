"""Additive normalized-unit continuation restore/export; no flow admission."""
import json
import math
from pathlib import Path
import physical_continuation_sdc_v1 as base
import common_eda_units_v1 as units

SCHEMA = 'acg.physical-continuation-sdc.v3'
ref, checked = base.ref, base.checked


def _base(report):
    if report['schemaVersion'] != SCHEMA:
        raise ValueError('normalized continuation schema required')
    return dict(report, schemaVersion=base.SCHEMA)


def prepare(plan_ref, receipt_ref, branch, expected_clocks, workdir):
    plan = json.loads(checked(plan_ref).read_text())
    units.validate_policy(plan)
    receipt = json.loads(checked(receipt_ref).read_text())
    if receipt.get('commonPhysicalReadback', {}).get('status') != 'NORMALIZED_UNITS_RC_MATCH':
        raise ValueError('normalized CTS evidence required')
    observed = receipt['branches'][branch]['commandUnitsReadback']
    units.compare(observed['wireRcSi'], units.WIRE_RC)
    units.compare(observed['finalWireRcSi'], units.WIRE_RC)
    for tag in ('ACG_COMMON_BEFORE_RC', 'ACG_COMMON_AFTER_SOURCE', 'ACG_COMMON_FINAL'):
        units.compare(observed[tag]['unitsSi'], units.SCALES)
        units.compare(observed[tag]['roundTrip'], [1.]*8)
    result = base.prepare(plan_ref, receipt_ref, branch, expected_clocks, workdir)
    path = checked(result['script'])
    text = path.read_text().replace('set_cmd_units -time ns -capacitance pF\n', '')
    source = 'source ' + base.quote(result['copies']['setRC']['path']) + '\n'
    if text.count(source) != 1:
        raise ValueError('exact RC restore source required')
    text = units.normalize_tcl('ACG_COMMON_BEFORE_RC') + text.replace(source, source +
        units.units_tcl('ACG_COMMON_AFTER_SOURCE') + '\n' + units.rc_tcl('ACG_COMMON_AFTER_SOURCE'))
    text += units.units_tcl('ACG_COMMON_FINAL') + '\n' + units.rc_tcl('ACG_COMMON_FINAL')
    path.write_text(text)
    result.update(schemaVersion=SCHEMA, script=ref(path), source=ref(__file__),
                  restoreSource=ref(base.__file__), unitSource=ref(units.__file__),
                  commonCommandUnits=plan['commonPolicy']['commandUnits'])
    recheck(result)
    return result


def recheck(report):
    base.recheck(_base(report))
    checked(report['restoreSource']); checked(report['unitSource'])
    if report['restoreSource'] != ref(base.__file__) or report['unitSource'] != ref(units.__file__):
        raise ValueError('continuation helper closure differs')


def verify(text, report):
    recheck(report)
    physical = units.verify(text)
    result = base.verify(text, _base(report))
    result.update(schemaVersion=SCHEMA, commandUnitsReadback=physical,
                  commonCommandUnits=report['commonCommandUnits'], eligibleForPpa=False)
    return result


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


def power_export_tcl():
    """Explicit UI export with native SI round-trip witness; not text report inference.
    Source Metrics.tcl uses raw design_power; do not scale that JSON blindly.
    This new export still needs its own installed native proof before PPA use.
    """
    return '\n'.join([
        units.units_tcl('ACG_POWER'),
        'set acg_power_scale [sta::power_ui_sta 1.0]',
        'set acg_power_si [lrange [sta::design_power [sta::cmd_scene]] 0 3]',
        'set acg_power_ui {}',
        'foreach value $acg_power_si {lappend acg_power_ui [sta::power_sta_ui $value]}',
        'puts "ACG_POWER_SCALE $acg_power_scale"',
        'puts "ACG_POWER_UI $acg_power_ui"',
        'puts "ACG_POWER_NATIVE_SI $acg_power_si"']) + '\n'


def power_watts(text):
    """Parse only our explicit exporter. Preserve originals and conversions."""
    units.record(text, 'ACG_POWER_UNITS', units.SCALES)
    units.record(text, 'ACG_POWER_ROUNDTRIP', [1.]*8)
    scale = units.record(text, 'ACG_POWER_SCALE', [1e-3])[0]
    def values(tag):
        rows = [line.split()[1:] for line in text.splitlines() if line.startswith(tag+' ')]
        if len(rows) != 1 or len(rows[0]) != 4:
            raise ValueError('missing or duplicate explicit power record')
        try: result = [float(x) for x in rows[0]]
        except (TypeError, ValueError): raise ValueError('invalid power') from None
        if any(not math.isfinite(x) or x < 0 for x in result):
            raise ValueError('invalid power')
        return result
    raw = values('ACG_POWER_UI'); native = values('ACG_POWER_NATIVE_SI')
    watts = [v*scale for v in raw]
    # Zero round trips exactly; no denominator floor or presumed SI metric unit.
    if any(a != b and not math.isclose(a, b, rel_tol=2e-6, abs_tol=0)
           for a, b in zip(watts, native)):
        raise ValueError('native power/UI conversion differs')
    return dict(powerUnit='W', rawUnit='mW', rawValues=raw, observedWattsPerUnit=scale,
                nativeSiValues=native, valuesW=dict(zip(('internal','switching','leakage','total'), watts)),
                installedExportProof=False, eligibleForPpa=False)
