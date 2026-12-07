#!/usr/bin/env python3
"""Experimental Ibex evidence and driver work; this module does not enable S4.

The draft driver is not production-ready: effective ORFS configuration, rendered
SDC provenance, the locked L3 score policy, native report paths and an end-to-end
run must be verified before it is connected to a runtime or used for acceptance.
"""
import json
import math
import re

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def validate_metrics(metrics, ir_log):
    """Validate native OpenROAD JSON metrics and PDNSim log (seconds are not inferred).

    OpenROAD metrics are area in µm², timing in ns, and power in W under the
    loaded Liberty unit conventions. The caller must verify those conventions,
    a frozen activity policy, detailed-route RCX SPEF, and all artifact hashes.
    """
    keys = {"wnsNs": "scan__timing__setup__wns", "tnsNs": "scan__timing__setup__tns",
            "powerW": "scan__power__total", "areaUm2": "scan__design__instance__area"}
    result = {}
    for name, key in keys.items():
        value = metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Missing finite native metric: " + key)
        result[name] = value
    if result["areaUm2"] <= 0 or result["powerW"] < 0:
        raise ValueError("Native area or power is invalid")
    drops = re.findall(r"(?m)^Worstcase IR drop:\s*(" + _NUMBER + r")\s+V\s*$", ir_log)
    if not drops:
        raise ValueError("PDNSim worst-case IR drop is missing")
    values = [float(value) for value in drops]
    if any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("PDNSim IR drop is invalid")
    result["irDropV"] = max(values)
    return result


def read_native_metrics(path, ir_log):
    with open(path, encoding="utf-8") as source:
        value = json.load(source)
    if not isinstance(value, dict):
        raise ValueError("Native metrics must be a JSON object")
    return validate_metrics(value, ir_log)


class RouterDrcViolation(ValueError):
    """Verified nonzero detailed-router markers; preserve as a distinct failure."""


def validate_route_drc(metrics):
    """Require the final detailed-router marker count; this is not foundry DRC or LVS."""
    if not isinstance(metrics, dict):
        raise ValueError("Router DRC metrics must be a JSON object")
    count = metrics.get("detailedroute__route__drc_errors")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("Missing or invalid final router DRC count")
    if count != 0:
        raise RouterDrcViolation("Final router DRC violations: " + str(count))
    return count


# The execution entry point takes a trusted, frozen per-run manifest. It never
# selects a technology library or substitutes missing results.
def verify_point_provenance(point, physical, characterized):
    """Require S3 and supplied physical provenance to refer to the same S2."""
    mode = physical.get("mode", "geometry-matched")
    if mode not in ("geometry-matched", "fixed-official-layout-recharacterization") or characterized.get("physicalMode", "geometry-matched") != mode:
        raise ValueError("Unknown or mismatched physical provenance mode")
    for key in ("widthUm", "lengthUm"):
        values = [point.get(key), characterized.get(key)]
        if mode == "geometry-matched": values.append(physical.get(key))
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0 for x in values) or any(abs(x-values[0]) > 1e-9 for x in values):
            raise ValueError("Physical/S3 provenance mismatch: " + key)
    if point.get("s2NetlistSha256") != characterized.get("s2NetlistSha256"):
        raise ValueError("Physical/S3 provenance mismatch: s2NetlistSha256")
    if point.get("lockDigest") != characterized.get("lockDigest") or point.get("geometryLockHash") != physical.get("geometryLockHash"):
        raise ValueError("Physical/S3 provenance mismatch: lock")
    for key in ("lockDigest", "geometryLockHash", "s2NetlistSha256"):
        if not isinstance(point.get(key), str) or not re.fullmatch(r"[a-f0-9]{64}", point[key]):
            raise ValueError("Invalid provenance hash: " + key)
    if mode == "fixed-official-layout-recharacterization":
        reference = physical.get("referenceNetlistSha256")
        if not isinstance(reference, str) or not re.fullmatch(r"[a-f0-9]{64}", reference) or characterized.get("referenceNetlistSha256") != reference:
            raise ValueError("Invalid official reference netlist binding")
    else:
        if physical.get("s2NetlistSha256") != point["s2NetlistSha256"]:
            raise ValueError("Physical/S3 provenance mismatch: s2NetlistSha256")
        if not isinstance(physical.get("builderIdentity"), str) or not physical["builderIdentity"].strip():
            raise ValueError("Physical provenance requires builder identity")
        if not isinstance(physical.get("builderSha256"), str) or not re.fullmatch(r"[a-f0-9]{64}", physical["builderSha256"]):
            raise ValueError("Physical provenance requires builder hash")
    if not characterized.get("sourceJobId") or not characterized.get("sourceResultId"):
        raise ValueError("S3 provenance requires source job and result identity")
    for key in ("s2AuditSha256", "libertySha256"):
        if not re.fullmatch(r"[a-f0-9]{64}", str(characterized.get(key, ""))):
            raise ValueError("Invalid S3 artifact hash: " + key)
    return mode + "; " + ("fixed official cell layouts, electrical recharacterization; resized transistor geometry is not layout-verified" if mode == "fixed-official-layout-recharacterization" else "supplied-locked-provenance; no independent LVS assertion")


def validate_activity(activity):
    """Require an explicit global activity/duty basis, never OpenSTA defaults."""
    if not isinstance(activity, dict) or activity.get("kind") != "global":
        raise ValueError("An explicit global activity and duty basis is required")
    if not isinstance(activity.get("label"), str) or not activity["label"].strip():
        raise ValueError("Activity basis label is required")
    for key in ("activity", "duty"):
        value = activity.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("Activity " + key + " must be finite and between zero and one")
    return activity


def checked_snapshot(source, destination, files):
    """Copy a fully enumerated, hash-frozen flow tree to a private directory."""
    import hashlib
    import shutil
    from pathlib import Path
    source, destination = Path(source).resolve(strict=True), Path(destination)
    if not isinstance(files, dict) or not files:
        raise ValueError("Frozen flow file inventory is required")
    actual = {}
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError("Flow snapshot must not contain symlinks")
        if path.is_file():
            actual[path.relative_to(source).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != files:
        raise ValueError("Flow snapshot differs from its frozen inventory")
    shutil.copytree(source, destination, symlinks=False)
    return destination


def _run_make(make, flow, variables, target, timeout):
    """Run actual ORFS make target; command values are passed without a shell."""
    import subprocess
    command = [make, "-C", str(flow), "--no-print-directory"]
    command.extend(key + "=" + str(value) for key, value in sorted(variables.items()))
    command.append(target)
    # SafeProcessRunner starts this driver as a dedicated process-group leader.
    # Keep every ORFS child in that group so its external cancellation fence
    # remains effective, and refuse direct execution in a shared group.
    import os
    import signal
    import time
    if os.getpgrp() != os.getpid():
        raise RuntimeError("Ibex make requires a dedicated driver process group")

    def cancel(_signum, _frame):
        raise RuntimeError("Ibex make cancelled")

    previous = signal.signal(signal.SIGTERM, cancel)

    def members():
        result = []
        for entry in os.scandir("/proc"):
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            if pid == os.getpid():
                continue
            try:
                if os.getpgid(pid) == os.getpgrp():
                    result.append(pid)
            except ProcessLookupError:
                pass
        return result

    def send(pids, sig):
        for pid in pids:
            try:
                # pidfd prevents signaling a recycled PID between enumeration
                # and delivery. Recheck group membership before sending.
                fd = os.pidfd_open(pid)
                try:
                    if os.getpgid(pid) == os.getpgrp():
                        signal.pidfd_send_signal(fd, sig)
                finally:
                    os.close(fd)
            except ProcessLookupError:
                pass

    try:
        return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout).stdout
    finally:
        # Prevent a repeated cancellation from interrupting the cleanup. The
        # outer worker's SIGKILL still targets this same group if we get stuck.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        try:
            send(members(), signal.SIGTERM)
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline and members():
                time.sleep(0.05)
            send(members(), signal.SIGKILL)
        finally:
            signal.signal(signal.SIGTERM, previous)



def verify_resolved_make(make, flow, variables, audit_manifest, destination, extra_keys=()):
    """Inspect make's expanded configuration, including inherited platform values."""
    import subprocess
    from pathlib import Path
    keys = ("BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES", "SC_LEF",
            "GDS_FILES", "ADDITIONAL_LIBS", "ADDITIONAL_LEFS", "ADDITIONAL_GDS",
            "DFF_LIB_FILE", "ADDITIONAL_TYP_LIBS", "ADDITIONAL_FAST_LIBS",
            "ADDITIONAL_SLOW_LIBS", "BLOCK_LEFS", "BLOCK_GDS", "BLOCK_TYP_LIBS",
            "BLOCK_FAST_LIBS", "BLOCK_SLOW_LIBS", "SDC_FILE", "RCX_RULES",
            "SKIP_DETAILED_ROUTE")
    hook_keys = ("PRE_FINAL_REPORT_TCL", "POST_FINAL_REPORT_TCL") if "PRE_FINAL_REPORT_TCL" in variables else ()
    keys += hook_keys + extra_keys
    extra = Path(destination)
    extra.write_text("".join("$(info SCAN_RESOLVED_" + k + "=$(" + k + "))\n" for k in keys) +
                     ".PHONY: scan-config-audit\nscan-config-audit:\n\t@true\n")
    command = [make, "-C", str(flow), "--no-print-directory", "-f", "Makefile", "-f", str(extra)]
    command.extend(key + "=" + str(value) for key, value in sorted(variables.items()))
    command.append("scan-config-audit")
    result = subprocess.run(command, check=True, text=True, capture_output=True, timeout=60)
    values = {}
    for line in result.stdout.splitlines():
        match = re.fullmatch(r"SCAN_RESOLVED_([A-Z_]+)=(.*)", line)
        if match:
            if match.group(1) in values:
                raise ValueError("Duplicate resolved ORFS configuration")
            values[match.group(1)] = match.group(2).split()
    if set(values) != set(keys):
        raise ValueError("Incomplete resolved ORFS configuration")
    expected = audit_manifest["resolvedConfig"]
    for key in keys[:10]:
        if values[key] != expected[key]:
            raise ValueError("Resolved ORFS configuration differs: " + key)
    for key in keys[10:18]:
        if values[key]:
            raise ValueError("Unexpected resolved ORFS library input: " + key)
    for key in ("SDC_FILE", "RCX_RULES", "SKIP_DETAILED_ROUTE") + hook_keys:
        if values[key] != str(variables[key]).split():
            raise ValueError("Resolved ORFS variable differs: " + key)
    return values


def validate_sdc_and_score(manifest):
    """Verify the exact rendered SDC and explicitly frozen score definition."""
    import hashlib
    from pathlib import Path
    sdc = manifest["renderedSdc"]
    data = Path(sdc["path"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != sdc["sha256"]:
        raise ValueError("Rendered SDC hash mismatch")
    period = sdc["normalizedClockPeriodNs"]
    if isinstance(period, bool) or not isinstance(period, (int, float)) or not math.isfinite(period) or period <= 0:
        raise ValueError("Invalid normalized clock period")
    if manifest["makeVariables"]["SDC_FILE"] != sdc["path"]:
        raise ValueError("Resolved SDC binding differs")
    score = manifest.get("scorePolicy")
    if score is not None and score != {"metric": "wnsNs", "direction": "higher-is-better"}:
        raise ValueError("Explicit supported L3 score policy required")
    return {"renderedSDCsha256": sdc["sha256"], "normalizedClockPeriodNs": period,
            "scorePolicy": score}


def configure_locked_python(spec, directory, environ):
    """Ensure env-python3 children resolve to the exact verified driver interpreter."""
    import hashlib
    import os
    import sys
    from pathlib import Path
    if not isinstance(spec, dict) or set(spec) != {"path", "sha256"}:
        raise ValueError("missing frozen Python interpreter")
    python = Path(spec["path"]).resolve(strict=True)
    if python != Path(sys.executable).resolve(strict=True) or not python.is_file() or hashlib.sha256(python.read_bytes()).hexdigest() != spec["sha256"]:
        raise ValueError("Python interpreter differs from lock")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "python3").symlink_to(python)
    environ["PATH"] = str(directory) + os.pathsep + environ.get("PATH", "")
    return python


def execute_native(manifest, workdir):
    """Execute locked ORFS synth and finish and validate required native evidence.

    The caller must verify the manifest itself against a locked hash before this
    function is invoked. Execution uses a private, fully inventoried flow copy.
    This driver is not a substitute for deployment validation with real assets.
    """
    import hashlib
    import shutil
    from pathlib import Path
    from scan_ibex_inputs import audit, verify
    provenance = verify_point_provenance(manifest["point"], manifest["physicalProvenance"], manifest["s3Provenance"])
    activity = validate_activity(manifest["activity"])
    sdc_provenance = validate_sdc_and_score(manifest)
    workdir = Path(workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=False)
    import os
    configure_locked_python(manifest.get("pythonExecutable"), workdir / "locked-bin", os.environ)
    flow = checked_snapshot(manifest["flowSource"], workdir / "flow", manifest["flowInventory"])
    make = str(verify(manifest["makeExecutable"]))
    audit_manifest = manifest["closureAudit"]
    # Verify approved cells before allowing either native stage to start.
    audit(audit_manifest)
    if manifest["s3Provenance"]["libertySha256"] not in [item["sha256"] for item in audit_manifest["customLibertyFiles"]]:
        raise ValueError("S3 Liberty is absent from audited libraries")
    for key, inputs in (("lefSha256", "customLefFiles"), ("gdsSha256", "customGdsFiles")):
        supplied = manifest["physicalProvenance"].get(key)
        if not isinstance(supplied, list) or not supplied or not set(supplied).issubset({item["sha256"] for item in audit_manifest[inputs]}):
            raise ValueError("Physical provenance is not linked to audited " + key)
    variables = manifest["makeVariables"].copy()
    if not isinstance(variables, dict):
        raise ValueError("Frozen make variables are required")
    forbidden = ("WORK_HOME", "FLOW_VARIANT", "GPL_RANDOM_SEED", "GRT_SEED", "OR_SEED",
                 "SKIP_DETAILED_ROUTE", "PRE_FINAL_REPORT_TCL", "POST_FINAL_REPORT_TCL")
    if any(key in variables for key in forbidden):
        raise ValueError("Reserved ORFS variable supplied")
    required = ("DESIGN_CONFIG", "RCX_RULES", "PWR_NETS_VOLTAGES", "SDC_FILE",
                "BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES",
                "SC_LEF", "GDS_FILES", "OPENROAD_EXE", "YOSYS_EXE")
    if any(not variables.get(key) for key in required):
        raise ValueError("Required frozen ORFS configuration missing")
    if any(variables.get(key, "") for key in ("ADDITIONAL_LIBS", "ADDITIONAL_LEFS", "ADDITIONAL_GDS")):
        raise ValueError("Additional technology libraries are forbidden")
    # Exact argv settings are checked against the closure audit.
    for key in ("BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES", "SC_LEF", "GDS_FILES"):
        if str(variables[key]).split() != audit_manifest["resolvedConfig"][key]:
            raise ValueError("ORFS variable differs from closure audit: " + key)
    for key in ("RCX_RULES", "SDC_FILE", "OPENROAD_EXE", "YOSYS_EXE", "DESIGN_CONFIG"):
        verify(manifest["frozenInputs"][key])
        if str(Path(variables[key]).resolve()) != str(Path(manifest["frozenInputs"][key]["path"]).resolve()):
            raise ValueError("ORFS input differs from frozen input: " + key)
    seed = manifest["seed"]
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647:
        raise ValueError("Invalid physical seed")
    variables.update(WORK_HOME=str(workdir / "work"), FLOW_VARIANT="scan", SKIP_DETAILED_ROUTE="0")
    resolved = verify_resolved_make(make, flow, variables, audit_manifest, workdir / "scan_resolved.mk")
    pre_hook = workdir / "scan_activity.tcl"
    pre_hook.write_text("set_power_activity -global -activity " + repr(activity["activity"]) +
                        " -duty " + repr(activity["duty"]) + "\n")
    post_hook = workdir / "scan_report.tcl"
    post_hook.write_text('set_cmd_units -time ns -power W\nutl::push_metrics_stage "scan__{}"\n' +
                         "report_worst_negative_slack_metric\nreport_tns_metric\n" +
                         "report_power_metric\nreport_design_area_metrics\n" +
                         "utl::pop_metrics_stage\nreport_power > $::env(REPORTS_DIR)/scan_power.rpt\n")
    import time
    deadline = time.monotonic() + 850
    (workdir / "synth.log").write_text(_run_make(make, flow, variables, "synth", max(1, deadline - time.monotonic())))
    variables.update(PRE_FINAL_REPORT_TCL=str(pre_hook), POST_FINAL_REPORT_TCL=str(post_hook),
                     GPL_RANDOM_SEED=str(seed), GRT_SEED=str(seed), OR_SEED=str(seed))
    resolved = verify_resolved_make(make, flow, variables, audit_manifest, workdir / "scan_resolved_finish.mk")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Native flow exceeded its deadline")
    (workdir / "finish.log").write_text(_run_make(make, flow, variables, "finish", remaining))
    results = workdir / "work" / "results" / manifest["platform"] / manifest["designNickname"] / "scan"
    logs = workdir / "work" / "logs" / manifest["platform"] / manifest["designNickname"] / "scan"
    reports = workdir / "work" / "reports" / manifest["platform"] / manifest["designNickname"] / "scan"
    def required_file(path):
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError("Missing native output: " + str(path))
        return path
    # Mapped and routed master closure is rechecked after native execution.
    audit_manifest = dict(audit_manifest)
    for key, filename in (("mappedVerilog", results / "1_2_yosys.v"), ("physicalDef", results / "6_final.def")):
        filename = required_file(filename)
        audit_manifest[key] = {"path": str(filename), "sha256": hashlib.sha256(filename.read_bytes()).hexdigest()}
    final_audit = audit(audit_manifest)
    files = {"gds": required_file(results / "6_final.gds"),
             "def": required_file(results / "6_final.def"),
             "spef": required_file(results / "6_final.spef"),
             "sta": required_file(reports / "6_finish.rpt"),
             "ir": required_file(logs / "6_report.log")}
    route_metrics = required_file(logs / "5_2_route.json")
    with route_metrics.open(encoding="utf-8") as source:
        route_drc_count = validate_route_drc(json.load(source))
    files["route-drc-metrics"] = route_metrics
    route_report = reports / "5_route_drc.rpt"
    if route_report.is_file() and route_report.stat().st_size:
        files["route-drc-report"] = route_report
    metrics = read_native_metrics(required_file(logs / "6_report.json"), files["ir"].read_text())
    metrics["routerDrcCount"] = route_drc_count
    output = workdir / "artifacts"
    output.mkdir()
    artifacts = {}
    files.update({"activity-hook": pre_hook, "report-hook": post_hook})
    for role, source in files.items():
        target = output / (role + (".txt" if role == "ir" else source.suffix))
        shutil.copyfile(source, target)
        artifacts[role] = {"path": str(target), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
    # Render only the actual final GDS with the frozen KLayout executable.
    import os
    import subprocess
    preview = output / "gds-preview.png"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    command = [audit_manifest["klayout"]["path"], "-b", "-r", str(Path(__file__).resolve()),
               "-rd", "scan_ibex_preview_json=" + json.dumps({"gds": str(output / "gds.gds"), "png": str(preview)})]
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=60, env=env, check=False)
        if process.returncode != 0 or not preview.is_file() or not preview.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("KLayout did not produce a GDS preview")
        artifacts["gds-preview"] = {"path": str(preview), "sha256": hashlib.sha256(preview.read_bytes()).hexdigest(),
                                    "gdsSha256": artifacts["gds"]["sha256"]}
        preview_status = "rendered from final GDS"
    except (OSError, subprocess.TimeoutExpired, ValueError):
        preview.unlink(missing_ok=True)
        preview_status = "unavailable"
    sdc_artifact = output / "rendered.sdc"
    shutil.copyfile(manifest["renderedSdc"]["path"], sdc_artifact)
    artifacts["sdc"] = {"path": str(sdc_artifact), "sha256": hashlib.sha256(sdc_artifact.read_bytes()).hexdigest()}
    if artifacts["sdc"]["sha256"] != sdc_provenance["renderedSDCsha256"]:
        raise ValueError("Rendered SDC changed during execution")
    if manifest.get("scorePolicy") is not None:
        metrics["l3Score"] = metrics["wnsNs"]
    evidence = {"schemaVersion": "dtco.ibex.provenance.v1", **sdc_provenance,
                "geometryProvenance": provenance, "physicalMode": manifest["physicalProvenance"].get("mode", "geometry-matched"), "physicalProvenanceSha256": manifest["s3Provenance"]["physicalProvenanceSha256"], "referenceNetlistSha256": manifest["physicalProvenance"].get("referenceNetlistSha256"), "s2NetlistSha256": manifest["point"]["s2NetlistSha256"], "resolvedConfig": resolved,
                "activity": activity, "point": manifest["point"], "artifacts": dict(artifacts), "gdsPreview": preview_status,
                "closureAudit": final_audit, "routerDrc": {"count": route_drc_count, "scope": "OpenROAD detailed-router markers; not independent foundry DRC or LVS"}}
    provenance_file = output / "provenance.json"
    provenance_file.write_text(json.dumps(evidence, allow_nan=False, indent=2))
    artifacts["provenance"] = {"path": str(provenance_file), "sha256": hashlib.sha256(provenance_file.read_bytes()).hexdigest()}
    return {"scanMetrics": metrics, "artifacts": artifacts, "activity": activity,
            "geometryProvenance": provenance, "provenance": evidence}


def main():
    import argparse
    import sys
    from pathlib import Path
    parser = argparse.ArgumentParser(description="Execute a prepared, locked Ibex native request")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        request = json.loads(Path(args.input).read_text())
        result = execute_native(request, args.output)
        Path(args.output, "result.json").write_text(json.dumps(result, allow_nan=False, indent=2))
        return 0
    except RouterDrcViolation as error:
        print("Ibex flow failed: " + str(error), file=sys.stderr)
        return 42
    except Exception as error:
        print("Ibex flow failed: " + str(error), file=sys.stderr)
        return 1


if "scan_ibex_preview_json" in globals():
    import pya
    spec = json.loads(scan_ibex_preview_json)
    layout = pya.Layout()
    layout.read(spec["gds"])
    tops = layout.top_cells()
    if len(tops) != 1 or tops[0].bbox().empty():
        raise ValueError("GDS preview requires one nonempty top cell")
    view = pya.LayoutView()
    view.show_layout(layout, False)
    view.max_hier()
    view.add_missing_layers()
    view.zoom_fit()
    view.save_image(spec["png"], 1200, 900)
elif __name__ == "__main__":
    raise SystemExit(main())
