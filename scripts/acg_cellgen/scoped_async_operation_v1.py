"""Explicit Ibex steady-state async-inactive scope; no library admission authority.

No native execution is performed here. The generated Tcl must run in a fresh
linked STA process against the exact declared inputs, before any scoped report.
"""
import hashlib
import json
import math
from pathlib import Path

SCHEMA = "acg.scoped-async-operation.v1"
FF = {"sky130_fd_sc_hd__dfrtp_1": "RESET_B",
      "sky130_fd_sc_hd__dfstp_1": "SET_B"}
POLICY = {"schema": SCHEMA, "mode": "steady-state-async-inactive-startup-excluded-v1",
          "controlPort": "rst_ni", "inactiveLevel": 1,
          "activityModel": "input-default-and-consumer-propagation",
          "inputActivityPerCycle": 0.1, "inputDuty": 0.5,
          "asyncDensity": 0, "asyncDuty": 1,
          "freshProcessRequired": True, "startupExcluded": True,
          "waveformCorrelationProven": False}
NORMAL_REQUIREMENTS = {
    "required": ["clock_to_q", "data_setup", "data_hold",
                 "clock_high_pulse", "clock_low_pulse", "measured_input_capacitance",
                 "normal_16_event_energy", "normal_8_quiet_state_leakage"],
    "excludedOnlyUnderVerifiedScope": ["async_assertion_to_q", "async_recovery",
                                     "async_removal", "async_active_pulse",
                                     "async_asserted_energy_and_leakage"],
    "fullModeAvailable": False}

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()

def file_ref(path):
    p = Path(path).resolve(strict=True)
    return {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}

def load_ref(ref):
    if file_ref(ref["path"])["sha256"] != ref["sha256"]:
        raise ValueError("input changed: " + ref["path"])
    return json.loads(Path(ref["path"]).read_text())

def connectivity(mapped, request, branch):
    """Admit only a direct rst_ni bit or literal high, never guessed cones."""
    if branch not in ("reference", "treatment"):
        raise ValueError("unknown branch")
    top = mapped["modules"][request["top"]]
    port = top["ports"].get(POLICY["controlPort"])
    if not port or port["direction"] != "input" or len(port["bits"]) != 1:
        raise ValueError("one scalar input rst_ni required")
    bit = port["bits"][0]
    if type(bit) is not int:
        raise ValueError("rst_ni must be an actual net bit")
    mapping = request["branches"][branch]["mapping"]
    records = []
    for name, cell in sorted(top["cells"].items()):
        source = cell["type"]
        if source not in FF:
            continue
        pin = FF[source]
        connection = cell["connections"].get(pin)
        if connection == ["1"]:
            origin = "literal-high"
        elif (connection and len(connection) == 1
              and type(connection[0]) is int and connection[0] == bit):
            origin = "rst_ni"
        else:
            raise ValueError("unproven async connection: " + name)
        entry = mapping[source]
        master = entry["master"]
        async_pin = entry["pins"][pin]
        if not all(isinstance(s, str) and s and "\n" not in s
                   for s in (name, master, async_pin)):
            raise ValueError("invalid instance/master/pin")
        records.append(dict(instance=name, sourceType=source, master=master,
            asyncPin=async_pin, origin=origin, inactiveLevel=1))
    if not records or len({r["instance"] for r in records}) != len(records):
        raise ValueError("missing or ambiguous selected FFs")
    if len({mapping[t]["master"] for t in FF}) != 2:
        raise ValueError("reset/set master identity must remain distinct")
    return records

def hx(value):
    return value.encode().hex()

def render_tcl(records, policy_digest):
    """Case only the source port. Pin activity follows proven logic, not vice versa."""
    rows = " ".join("{%s %s %s}" % tuple(hx(r[k]) for k in
        ("instance", "master", "asyncPin")) for r in records)
    masters = " ".join(hx(x) for x in sorted({r["master"] for r in records}))
    return """# Generated scoped-mode hook. Fresh linked STA process required.
proc acg_hex {s} { binary encode hex [encoding convertto utf-8 $s] }
proc acg_unhex {s} { encoding convertfrom utf-8 [binary decode hex $s] }
set acg_expected [dict create]
foreach r {ROWS} {
  lassign $r ni mi pi
  dict set acg_expected [acg_unhex $ni] [list [acg_unhex $mi] [acg_unhex $pi]]
}
set acg_masters {}
foreach h {MASTERS} { lappend acg_masters [acg_unhex $h] }
set acg_port [get_ports rst_ni]
if {[llength $acg_port] != 1} { error "rst_ni port absent or ambiguous" }
unset_power_activity -global
unset_power_activity -pins [get_pins -hierarchical *]
unset_power_activity -input_ports [all_inputs]
set_case_analysis 1 $acg_port
if {[sta::pin_case_logic_value [sta::get_port_pin $acg_port]] ne "1"} {
  error "source case analysis not installed"
}
set_power_activity -input -activity 0.1 -duty 0.5
set_power_activity -input_ports $acg_port -density 0 -duty 1
set acg_found [dict create]
foreach cell [get_cells -hierarchical *] {
  set master [get_property $cell ref_name]
  if {$master ni $acg_masters} { continue }
  set name [get_property $cell full_name]
  if {![dict exists $acg_expected $name]} { error "unexpected selected FF $name" }
  lassign [dict get $acg_expected $name] expected_master expected_pin
  if {$master ne $expected_master} { error "selected master mismatch $name" }
  set matches {}
  foreach p [get_pins -of_objects $cell] {
    if {[get_property $p name] eq $expected_pin} { lappend matches $p }
  }
  if {[llength $matches] != 1} { error "async pin absent or ambiguous $name" }
  set pin [lindex $matches 0]
  if {[sta::pin_case_logic_value $pin] in {0 1}} {
    error "per-pin case could hide connectivity $name"
  }
  if {[sta::pin_sim_logic_value $pin] ne "1"} { error "async not inactive $name" }
  dict set acg_found $name $pin
}
if {[dict size $acg_found] != [dict size $acg_expected]} {
  error "selected FF inventory mismatch"
}
# This is an analytical activity consequence of observed constant logic.
# It does not force any logic value or establish waveform correlation.
dict for {name pin} $acg_found {
  set_power_activity -pins [list $pin] -density 0 -duty 1
}
puts "ACG_SCOPE_BEGIN DIGEST"
foreach name [lsort [dict keys $acg_found]] {
  set pin [dict get $acg_found $name]
  lassign [dict get $acg_expected $name] master port
  set logic [sta::pin_sim_logic_value $pin]
  lassign [get_property $pin activity] density duty origin
  if {$logic ne "1" || $density != 0 || $duty != 1 || $origin eq "global"} {
    error "async activity/logic readback failed $name"
  }
  puts [join [list ACG_ASYNC [acg_hex $name] [acg_hex $master] [acg_hex $port] $logic $density $duty $origin] "\t"]
}
lassign [get_property $acg_port activity] density duty origin
if {$density != 0 || $duty != 1 || $origin eq "global"} {
  error "source activity override failed"
}
puts "ACG_SCOPE_END DIGEST"
""".replace("ROWS", rows).replace("MASTERS", masters).replace("DIGEST", policy_digest)

def verify_readback(text, records, policy_digest):
    """Structural result checker; authentication/actual tool execution is separate."""
    begin = "ACG_SCOPE_BEGIN " + policy_digest
    end = "ACG_SCOPE_END " + policy_digest
    lines = text.splitlines()
    if lines.count(begin) != 1 or lines.count(end) != 1:
        raise ValueError("missing/duplicate policy-bound completed readback")
    lo, hi = lines.index(begin), lines.index(end)
    if hi <= lo:
        raise ValueError("unordered completion")
    expected = {r["instance"]: r for r in records}
    found = {}
    for line in lines[lo+1:hi]:
        if not line.startswith("ACG_ASYNC\t"):
            continue
        values = line.split("\t")
        if len(values) != 8:
            raise ValueError("bad async readback")
        _, name, master, pin, logic, density, duty, origin = values
        name, master, pin = (bytes.fromhex(v).decode() for v in (name,master,pin))
        if name in found or name not in expected:
            raise ValueError("duplicate/unexpected instance")
        r = expected[name]
        d, u = float(density), float(duty)
        if (master != r["master"] or pin != r["asyncPin"] or logic != "1"
            or not math.isfinite(d) or not math.isfinite(u)
            or d != 0 or u != 1 or origin in ("global", "unknown", "")):
            raise ValueError("inactive mode unproven")
        found[name] = dict(logic=logic, density=d, duty=u, origin=origin)
    if set(found) != set(expected):
        raise ValueError("incomplete selected async inventory")
    return dict(schema=SCHEMA, observedAsyncPins=len(found), policyDigest=policy_digest,
                scopedReadbackSatisfied=True, eligibleForFlow=False,
                actualArtifactAuthentication=False, fullModeAvailable=False)

def prepare(request_path, output):
    output = Path(output)
    output.mkdir(exist_ok=False, parents=True)
    request_ref = file_ref(request_path)
    request = load_ref(request_ref)
    mapped = load_ref(request["mapped"])
    sdc = request["sdc"]
    if file_ref(sdc["path"])["sha256"] != sdc["sha256"]:
        raise ValueError("base SDC changed")
    base_sdc = Path(sdc["path"]).read_text()
    # This narrow mode cannot hide preexisting per-instance/other control cases.
    if "set_case_analysis" in base_sdc or "set_logic_" in base_sdc:
        raise ValueError("base case assumptions require separate review")
    policy = dict(POLICY, mapped=request["mapped"], baseSdc=sdc, mappingRequest=request_ref,
                  requiredMetrics=NORMAL_REQUIREMENTS)
    pd = digest(policy)
    result = dict(schema=SCHEMA, policy=policy, policyDigest=pd,
                  request=request_ref, branches={}, nativeRun=False,
                  eligibleForFlow=False, fullModeAvailable=False)
    for branch in ("reference", "treatment"):
        records = connectivity(mapped, request, branch)
        tcl = output / (branch + "-mode.tcl")
        tcl.write_text(render_tcl(records, pd))
        result["branches"][branch] = dict(records=records, hook=file_ref(tcl),
            counts={t:sum(r["sourceType"]==t for r in records) for t in FF},
            literalHigh=sum(r["origin"]=="literal-high" for r in records))
    (output/"plan.json").write_text(json.dumps(result,indent=2,sort_keys=True)+"\n")
    return result
