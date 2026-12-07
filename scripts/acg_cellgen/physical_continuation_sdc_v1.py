"""Source-bound post-CTS constraint restoration; preparation is not native proof."""
import hashlib
import json
import math
from pathlib import Path
import scoped_async_runtime_v1 as scoped

SCHEMA = "acg.physical-continuation-sdc.v1"


def ref(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def checked(value):
    if (type(value) is not dict or set(value) != {"path", "sha256"}
            or type(value["path"]) is not str or not Path(value["path"]).is_absolute()
            or ref(value["path"])["sha256"] != value["sha256"]):
        raise ValueError("constraint source reference missing or changed")
    return Path(value["path"]).resolve()


def quote(value):
    # Braces cannot safely quote arbitrary Tcl paths; escape every substitution.
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"').replace('$', '\\$').replace('[', '\\[').replace(']', '\\]').replace('\n', '\\n') + '"'


def prepare(plan_ref, receipt_ref, branch, expected_clocks, workdir):
    plan = json.loads(checked(plan_ref).read_text())
    b = plan["branches"][branch]
    policy = plan["commonPolicy"]
    receipt = json.loads(checked(receipt_ref).read_text())
    actual = receipt['branches'][branch]
    if (receipt['plan'] != plan_ref or receipt['status'] != 'STRUCTURAL_CTS_ONLY'
            or receipt.get('inputsUnchanged') is not True or actual['status'] != 'STRUCTURAL_CTS_ONLY'
            or actual['process']['exitCode'] != 0 or actual['process']['groupAbsent'] is not True):
        raise ValueError("successful unchanged CTS receipt required")
    script = checked(actual['script']).read_text()
    inputs = {"ctsPlan": plan_ref, "ctsReceipt": receipt_ref, "ctsScript": actual['script'], "checkpoint": actual['checkpoint'],
              "renderedSdc": b["manifest"]["renderedSdc"], "setRC": plan["setRC"]}
    for value in inputs.values(): checked(value)
    report = scoped.validate(b["manifest"])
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
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=False)
    copies = {}
    for key in ("renderedSdc", "setRC"):
        path = workdir / (key + '.tcl')
        path.write_bytes(checked(inputs[key]).read_bytes())
        copies[key] = ref(path)
        if copies[key]['sha256'] != inputs[key]['sha256']: raise ValueError("copy changed")
    body = ['# Restore exact scoped inputs; no prior stage SDC substitution.',
            'set_cmd_units -time ns -capacitance pF',
            'read_sdc ' + quote(copies['renderedSdc']['path']),
            'source ' + quote(copies['setRC']['path'])] + transitions + [
            'if {![llength [all_clocks]]} {error "no clocks after restore"}',
            'set_propagated_clock [all_clocks]', scoped.hook(report),
            'puts "ACG_CLOCK_RESTORE_BEGIN"',
            'foreach clk [all_clocks] {',
            '  if {![get_property $clk is_propagated]} {error "clock not propagated"}',
            '  set srcs {}',
            '  foreach pin [get_property $clk sources] {lappend srcs [get_property $pin full_name]}',
            '  puts [join [list ACG_CLOCK [binary encode hex [get_property $clk full_name]] [get_property $clk period] 1 [binary encode hex [join [lsort $srcs] "\\0"]]] "\\t"]',
            '}', 'puts "ACG_CLOCK_RESTORE_END"']
    native = workdir / 'restore.tcl'
    native.write_text('\n'.join(body) + '\n')
    result = dict(schemaVersion=SCHEMA, status="PREPARED_NOT_EXECUTED", inputs=inputs,
                  copies=copies, script=ref(native), expectedClocks=clocks,
                  source=ref(__file__), manifest=b['manifest'], scopedReport=report,
                  nativeRestoreVerified=False, eligibleForFlow=False, eligibleForPpa=False)
    recheck(result)
    return result


def recheck(report):
    if report['schemaVersion'] != SCHEMA: raise ValueError("wrong restore schema")
    for value in list(report['inputs'].values()) + list(report['copies'].values()) + [report['script'], report['source']]:
        checked(value)
    scoped.recheck(report['manifest'], report['scopedReport'])


def verify(text, report):
    recheck(report)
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
                clocks=clocks, scopedReadback=activity, inputs=report['inputs'], script=report['script'],
                eligibleForFlow=False, eligibleForPpa=False)
