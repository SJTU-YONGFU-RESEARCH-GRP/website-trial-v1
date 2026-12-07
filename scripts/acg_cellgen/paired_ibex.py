#!/usr/bin/env python3
"""Independent fixed ORFS paired branch driver; admission remains disabled.

The server must authenticate the complete common plan, both library packages,
and a candidate-bound qualification before invoking this internal driver.
"""
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dtco"))
import scan_ibex
from scan_ibex import (validate_activity, checked_snapshot, configure_locked_python,
                       _run_make, verify_resolved_make, validate_route_drc,
                       read_native_metrics, RouterDrcViolation)

PAIR_CONDITION_KEYS = ("VERILOG_FILES", "CORE_UTILIZATION", "PLACE_DENSITY_LB_ADDON", "PLACE_DENSITY")


def design_conditions(resolved):
    import hashlib
    from math import isfinite
    rtl = resolved["VERILOG_FILES"]
    if not rtl or any(not Path(name).is_absolute() for name in rtl):
        raise ValueError("Cannot bind the paired design RTL files")
    conditions = {"rtlSha256": [hashlib.sha256(Path(name).read_bytes()).hexdigest() for name in rtl]}
    for key in PAIR_CONDITION_KEYS[1:]:
        # ORFS can omit the density increment or use its absolute placement-density mode.
        value = resolved[key]
        if value and (len(value) != 1 or not isfinite(float(value[0]))):
            raise ValueError("Invalid paired placement setting: " + key)
        conditions[key] = float(value[0]) if value else None
    return conditions


def prepare_activity(manifest):
    """Hash every imported scoped helper before import; legacy mode stays exact."""
    if manifest.get("activity",{}).get("kind")!="scoped-async-inactive-v1":
        return validate_activity(manifest["activity"]),None
    from scan_ibex_inputs import verify
    policy=manifest["activity"]["policy"]
    data=json.loads(verify(policy).read_text())
    names=("scoped_async_runtime_v1.py","scoped_async_operation_v1.py","support_role_resolver.py")
    helpers=data.get("helpers")
    if not isinstance(helpers,list) or len(helpers)!=len(names):
        raise ValueError("complete scoped activity helper inventory required")
    root=Path(__file__).resolve().parent
    for ref,name in zip(helpers,names):
        if Path(ref["path"]).resolve()!=root/name:
            raise ValueError("scoped activity import layout differs")
        verify(ref)
    import scoped_async_runtime_v1 as scoped
    report=scoped.validate(manifest)
    return dict(kind=report["kind"],policy=policy,policyDigest=report["policyDigest"],
        assumptions="Normal operation: reset/set inactive; startup excluded",
        activityModel=report["policy"]["policy"]["activityModel"]),report

def prepare_physical(manifest, flow, variables, workdir, support_report):
    """Opt-in common overlay; verify its entrypoint before importing it."""
    declared = ("physicalFlowIntegration" in manifest or "commonPhysicalIntegration" in manifest)
    if not declared:
        return None, variables
    config = manifest.get("physicalFlowIntegration")
    if not isinstance(config, dict) or config != manifest.get("commonPhysicalIntegration"):
        raise ValueError("Physical integration differs from common pair binding")
    from scan_ibex_inputs import verify
    expected = Path(__file__).resolve().with_name("paired_physical_flow_v1.py")
    if verify(config["helper"]).resolve() != expected:
        raise ValueError("Physical helper import identity differs")
    import paired_physical_flow_v1 as physical
    report, variables = physical.prepare(manifest, flow, variables, workdir, support_report)
    return report, variables


def prepare_guarded_cts_handoff(manifest, physical_report, results, workdir):
    """Freeze completed CTS inputs; this function never launches or publishes."""
    import paired_physical_flow_v1 as physical
    physical.recheck(physical_report)
    checkpoint = physical.reference(Path(results) / "4_cts.odb")
    if Path(checkpoint["path"]).stat().st_size == 0:
        raise ValueError("Empty completed CTS checkpoint")
    bindings = {}
    def collect(value):
        if isinstance(value, dict):
            if set(value) == {"path", "sha256"}:
                physical.checked(value)
                previous = bindings.setdefault(value["path"], value["sha256"])
                if previous != value["sha256"]:
                    raise ValueError("Conflicting CTS source identity")
            else:
                for item in value.values(): collect(item)
        elif isinstance(value, list):
            for item in value: collect(item)
    collect(manifest)
    collect(physical_report)
    collect(checkpoint)
    source = Path(workdir) / "actual-cts-source-manifest.json"
    with source.open("x") as stream:
        json.dump({"bindings": bindings}, stream, indent=2, sort_keys=True)
        stream.write("\n")
    handoff = physical.prepare_handoff(physical_report, checkpoint, physical.reference(source),
        physical_report["openroad"], physical_report["technology"], Path(workdir) / "post-cts-pdn")
    physical.handoff_action(handoff, physical.reference(Path(results) / "4_cts.odb"))
    return handoff


def publish_cts_candidate(handoff, execution, checkpoint):
    """Publish only the verified candidate, retaining the immutable CTS source."""
    import os
    import shutil
    import tempfile
    import paired_physical_flow_v1 as physical
    checkpoint = Path(checkpoint)
    action = physical.handoff_action(handoff, physical.reference(checkpoint), execution)
    if action["action"] == "reuse-verified-candidate":
        return action
    if action["action"] != "publish-candidate":
        raise ValueError("Verified PDN publication action required")
    candidate = action["candidate"]
    physical.checked(candidate)
    fd, temporary = tempfile.mkstemp(prefix=".pdn-", dir=checkpoint.parent)
    try:
        with os.fdopen(fd, "wb") as target, open(candidate["path"], "rb") as source:
            shutil.copyfileobj(source, target); target.flush(); os.fsync(target.fileno())
        if physical.reference(temporary)["sha256"] != candidate["sha256"]:
            raise ValueError("PDN candidate changed while copying")
        physical.handoff_action(handoff, physical.reference(checkpoint), execution)
        physical.checked(candidate)
        os.replace(temporary, checkpoint)
        directory = os.open(checkpoint.parent, os.O_RDONLY)
        try: os.fsync(directory)
        finally: os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return physical.handoff_action(handoff, physical.reference(checkpoint), execution)


def execute_cts_pdn(handoff, lease, results, workdir, deadline):
    """Scheduler-owned opt-in. No earlier placement result is consumed as CTS proof."""
    import time
    import paired_physical_flow_v1 as physical
    physical.checked(lease)
    physical._handoff_inputs(handoff)
    if deadline - time.monotonic() < physical.PDN_POLICY["timeoutSeconds"] + physical.PDN_POLICY["cleanupSeconds"]:
        raise TimeoutError("Insufficient paired deadline for the frozen PDN resource envelope")
    config = physical.validate_pdn(handoff["physical"]["commonInput"]["pdn"])
    runner_ref = next(r for r in config["helpers"] if Path(r["path"]).name == "pdn_landing_stage_runner_v4.py")
    physical.checked(runner_ref)
    import pdn_landing_stage_runner_v4 as runner
    if Path(runner.__file__).resolve() != Path(runner_ref["path"]):
        raise ValueError("PDN runner import identity differs")
    run_dir = Path(workdir) / "post-cts-pdn-execution"
    status = runner.main(handoff["request"]["path"], handoff["request"]["sha256"],
        lease["path"], lease["sha256"], str(run_dir))
    physical.checked(lease); physical.checked(runner_ref)
    execution = physical.reference(run_dir / "result.json")
    if status != 0:
        raise ValueError("Actual post-CTS PDN stage failed; finish remains unavailable")
    verified = physical.verified_handoff(handoff, execution)
    published = publish_cts_candidate(handoff, execution, Path(results) / "4_cts.odb")
    if published["action"] != "reuse-verified-candidate":
        raise ValueError("PDN checkpoint publication not verified")
    return dict(verified, schedulingLease=lease, publishedCheckpoint=physical.reference(Path(results) / "4_cts.odb"))


def audit_finished_pdn(manifest, support_report, handoff, pdn_report, results, workdir, deadline):
    """Fresh bounded OpenROAD process reads the exact final ODB and real PG graph."""
    import time
    import paired_physical_flow_v1 as physical
    physical._handoff_inputs(handoff)
    final = physical.reference(Path(results) / "6_final.odb")
    audit_dir = Path(workdir) / "final-pdn-audit"
    audit_dir.mkdir(exist_ok=False)
    payload = dict(finalOdb=final, manifest=manifest, support=support_report,
        handoff=handoff, execution=pdn_report["execution"])
    request = physical._write_new(audit_dir / "request.json", payload)
    output = audit_dir / "result.json"
    script = audit_dir / "audit.py"
    script.write_text("import sys,json\nfrom pathlib import Path\n"
        + "sys.path.insert(0," + repr(str(Path(__file__).resolve().parent)) + ")\n"
        + "import paired_physical_flow_v1 as p\n"
        + "r=json.loads(p.checked(" + repr(request) + ").read_text())\n"
        + "v=p.audit_final_native(r['finalOdb'],r['manifest'],r['support'],r['handoff'],r['execution'])\n"
        + "Path(" + repr(str(output)) + ").write_text(json.dumps(v,allow_nan=False,indent=2)+'\\n')\n")
    return run_finished_pdn_audit(handoff, audit_dir, script, output, request, deadline)


def run_finished_pdn_audit(handoff, audit_dir, script, output, request, deadline):
    import os
    import time
    import paired_physical_flow_v1 as physical
    config = physical.validate_pdn(handoff["physical"]["commonInput"]["pdn"])
    physical.checked(config["supervisor"])
    sys.path.insert(0, str(Path(config["supervisor"]["path"]).parent))
    import supervisor
    if Path(supervisor.__file__).resolve() != Path(config["supervisor"]["path"]):
        raise ValueError("Final audit supervisor import identity differs")
    script_ref = physical.reference(script)
    remaining = min(physical.PDN_POLICY["timeoutSeconds"], deadline - time.monotonic())
    if remaining <= 0: raise TimeoutError("Paired deadline expired before final PG audit")
    env = {k:v for k,v in os.environ.items() if k in ("PATH","HOME","LANG","LC_ALL")}
    env.update(OMP_NUM_THREADS="1",OPENBLAS_NUM_THREADS="1",MKL_NUM_THREADS="1",LC_ALL="C")
    argv = [handoff["openroad"]["path"],"-exit","-threads","1","-python",str(script)]
    physical._write_new(audit_dir/"invocation.json",dict(argv=argv,script=script_ref,request=request,environment=env))
    process = supervisor.run(argv,audit_dir/"native.log",audit_dir/"process.json",remaining,env)
    physical._handoff_inputs(handoff);physical.checked(script_ref);physical.checked(request)
    if process.get("status")!="COMPLETED" or process.get("exitCode")!=0 or process.get("groupAbsent") is not True:
        raise ValueError("Fresh final native PG audit failed or did not clean up")
    result_ref = physical.reference(output)
    result = json.loads(physical.checked(result_ref).read_text())
    if result.get("schemaVersion")!="acg.paired-final-pg-audit.v1" or result.get("qualification")!="geometry_only":
        raise ValueError("Fresh final PG audit output invalid")
    payload = json.loads(physical.checked(request).read_text())
    if result.get("finalOdb") != payload["finalOdb"] or result.get("nativeStageRequest") != handoff["request"]:
        raise ValueError("Fresh final PG audit output identity differs")
    physical.checked(payload["finalOdb"])
    return result_ref


def execute_native(manifest, workdir, pdn_lease=None):
    """Execute locked ORFS synth and finish and validate required native evidence.

    The caller must verify the manifest itself against a locked hash before this
    function is invoked. Execution uses a private, fully inventoried flow copy.
    This driver is not a substitute for deployment validation with real assets.
    """
    import hashlib
    import shutil
    from pathlib import Path
    from scan_ibex_inputs import audit, verify
    if manifest.get("schemaVersion") != "acg.paired-ibex-native.v1" or manifest.get("branch") not in ("reference", "treatment") or not re.fullmatch(r"[a-f0-9]{64}", str(manifest.get("planSha256", ""))):
        raise ValueError("Invalid paired immutable plan identity")
    timeout = manifest.get("timeoutSeconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 7200:
        raise ValueError("Invalid bounded paired flow timeout")
    provenance = {"planSha256": manifest["planSha256"], "branch": manifest["branch"]}
    activity, scoped_report = prepare_activity(manifest)
    sdc = manifest["renderedSdc"]
    verify(sdc)
    sdc_provenance = {"renderedSDCsha256": sdc["sha256"]}
    workdir = Path(workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=False)
    import os
    configure_locked_python(manifest.get("pythonExecutable"), workdir / "locked-bin", os.environ)
    flow = checked_snapshot(manifest["flowSource"], workdir / "flow", manifest["flowInventory"])
    make = str(verify(manifest["makeExecutable"]))
    audit_manifest = manifest["closureAudit"]
    # Support masters are derived and catalog-checked before the first audit.
    if manifest["selectedLibertySha256"] not in [item["sha256"] for item in audit_manifest["customLibertyFiles"]]:
        raise ValueError("Selected Liberty is absent from audited libraries")
    for key, inputs in (("selectedLefSha256", "customLefFiles"), ("commonGdsSha256", "customGdsFiles")):
        supplied = [manifest.get(key)]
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
    if not (seed is None and manifest.get("observedBaselineInventorySha256")) and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2147483647):
        raise ValueError("Invalid physical seed")
    variables.update(WORK_HOME=str(workdir / "work"), FLOW_VARIANT="scan", SKIP_DETAILED_ROUTE="0")
    # Branch support roles are derived from hash-verified selected inputs, never the
    # sky130hd defaults. Parse evidence does not qualify a native support library.
    import support_role_integration_v1 as support
    support_report, variables = support.prepare(manifest, variables, workdir / "support-bindings.json")
    physical_report, variables = prepare_physical(manifest, flow, variables, workdir / "physical", support_report)
    audit_manifest = dict(audit_manifest, supportMasters=support_report["supportMasters"])
    audit(audit_manifest)
    support_capture = support.capture(make, flow, variables, support_report, workdir / "support-capture.mk")
    (workdir / "support-capture.json").write_text(json.dumps(support_capture, indent=2) + "\n")
    support.require_native_qualification(support_report)
    resolved = verify_resolved_make(make, flow, variables, audit_manifest, workdir / "scan_resolved.mk", PAIR_CONDITION_KEYS)
    initial_conditions = design_conditions(resolved)
    pre_hook = workdir / "scan_activity.tcl"
    if scoped_report is not None:
        import scoped_async_runtime_v1 as scoped
        pre_hook.write_text(scoped.hook(scoped_report))
    else:
        pre_hook.write_text("set_power_activity -global -activity " + repr(activity["activity"]) +
                            " -duty " + repr(activity["duty"]) + "\n")
    post_hook = workdir / "scan_report.tcl"
    post_hook.write_text('set_cmd_units -time ns -power W\nutl::push_metrics_stage "scan__{}"\n' +
                         "report_worst_negative_slack_metric\nreport_tns_metric\n" +
                         "report_power_metric\nreport_design_area_metrics\n" +
                         "utl::pop_metrics_stage\nreport_power > $::env(REPORTS_DIR)/scan_power.rpt\n")
    import time
    deadline = time.monotonic() + timeout
    def logged_make(target, remaining):
        import subprocess
        log = workdir / (target + ".log")
        try:
            support.recheck(support_report)
            if physical_report is not None:
                import paired_physical_flow_v1 as physical
                physical.recheck(physical_report)
            if scoped_report is not None:scoped.recheck(manifest,scoped_report)
            support.capture(make, flow, variables, support_report, workdir / (target + "-support-capture.mk"), timeout=min(15, remaining))
            support.require_native_qualification(support_report)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Paired flow deadline expired during support audit")
            output = _run_make(make, flow, variables, target, remaining)
            if physical_report is not None:physical.recheck(physical_report)
            if scoped_report is not None:scoped.recheck(manifest,scoped_report)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
            captured = error.stdout or error.output or ""
            if isinstance(captured, bytes):
                captured = captured.decode("utf-8", errors="replace")
            log.write_text(captured)
            raise
        log.write_text(output)
    logged_make("synth", max(1, deadline - time.monotonic()))
    variables.update(PRE_FINAL_REPORT_TCL=str(pre_hook), POST_FINAL_REPORT_TCL=str(post_hook))
    if seed is not None:
        variables.update(GPL_RANDOM_SEED=str(seed), GRT_SEED=str(seed), OR_SEED=str(seed))
    resolved = verify_resolved_make(make, flow, variables, audit_manifest, workdir / "scan_resolved_finish.mk", PAIR_CONDITION_KEYS)
    if design_conditions(resolved) != initial_conditions:
        raise ValueError("Paired design inputs or placement settings changed during execution")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Native flow exceeded its deadline")
    results = workdir / "work" / "results" / manifest["platform"] / manifest["designNickname"] / "scan"
    pdn_report = None
    if physical_report is not None:
        import paired_physical_flow_v1 as physical
        logged_make("cts", remaining)
        handoff = prepare_guarded_cts_handoff(manifest, physical_report, results, workdir)
        if pdn_lease is None:
            physical.require_post_cts_pdn(physical_report)
            raise ValueError("Paired PDN execution requires explicit scheduler lease; do not run finish")
        pdn_report = execute_cts_pdn(handoff, pdn_lease, results, workdir, deadline)
    elif pdn_lease is not None:
        raise ValueError("PDN lease requires the common physical integration")
    logged_make("finish", deadline - time.monotonic())
    if pdn_report is not None:
        final_pdn_audit = audit_finished_pdn(manifest, support_report, handoff, pdn_report,
            results, workdir, deadline)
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
    scoped_readback=None
    if scoped_report is not None:
        scoped.recheck(manifest,scoped_report)
        scoped_readback=scoped.readback(files["ir"].read_text(),scoped_report)
        scoped_readback.update(actualMappedVerilog=audit_manifest["mappedVerilog"],
            actualPhysicalDef=audit_manifest["physicalDef"],selectedLiberty=scoped_report["selectedLiberty"])
        scoped_path=workdir/"scoped-activity-readback.json"
        scoped_path.write_text(json.dumps(scoped_readback,allow_nan=False,indent=2)+"\n")
        policy_path=Path(scoped_report["policyRef"]["path"])
        files.update({"scoped-activity-readback":scoped_path,"scoped-activity-policy":policy_path})
    metrics = read_native_metrics(required_file(logs / "6_report.json"), files["ir"].read_text())
    metrics["routerDrcCount"] = route_drc_count
    output = workdir / "artifacts"
    output.mkdir()
    artifacts = {}
    files.update({"activity-hook": pre_hook, "report-hook": post_hook})
    if pdn_report is not None:
        files.update({"post-cts-pdn-execution":Path(pdn_report["execution"]["path"]),
            "post-cts-pdn-handoff":Path(workdir)/"post-cts-pdn/handoff.json",
            "final-native-pg-audit":Path(final_pdn_audit["path"])})
    for role, source in files.items():
        target = output / (role + (".txt" if role == "ir" else source.suffix))
        shutil.copyfile(source, target)
        artifacts[role] = {"path": str(target), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
    # Render only the actual final GDS with the frozen KLayout executable.
    import os
    import subprocess
    preview = output / "gds-preview.png"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    command = [audit_manifest["klayout"]["path"], "-b", "-r", str(Path(scan_ibex.__file__).resolve()),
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
    evidence = {"schemaVersion": "acg.paired-ibex.provenance.v1", **sdc_provenance,
                "planSha256": manifest["planSha256"], "branch": manifest["branch"],
                "selectedLibertySha256": manifest["selectedLibertySha256"],
                "selectedLefSha256": manifest["selectedLefSha256"], "commonGdsSha256": manifest["commonGdsSha256"],
                "resolvedConfig": resolved, "activity": activity, "seed": seed,
                "designConditions": initial_conditions,
                "supportRoleBindings": support_report, "supportMakeCapture": support_capture,
                "scopedActivityReadback": scoped_readback,
                "postCtsPdn": pdn_report,
                "finalNativePgAudit": final_pdn_audit if pdn_report is not None else None,
                "artifacts": dict(artifacts), "gdsPreview": preview_status, "closureAudit": final_audit,
                "routerDrc": {"count": route_drc_count, "scope": "OpenROAD detailed-router markers; not independent foundry DRC or LVS"}}
    if scoped_report is not None:scoped.recheck(manifest,scoped_report)
    provenance_file = output / "provenance.json"
    provenance_file.write_text(json.dumps(evidence, allow_nan=False, indent=2))
    artifacts["provenance"] = {"path": str(provenance_file), "sha256": hashlib.sha256(provenance_file.read_bytes()).hexdigest()}
    return {"metrics": metrics, "artifacts": artifacts, "activity": activity, "planIdentity": provenance, "provenance": evidence}



def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--pdn-lease", help="Internal scheduler-owned diagnostic only; no public default")
    parser.add_argument("--pdn-lease-sha256")
    args = parser.parse_args()
    try:
        request = json.loads(Path(args.input).read_text())
        # Official baseline diagnostics explicitly bind and recheck the observed
        # host snapshot on both sides of native execution. This is not a
        # substitute for candidate qualification or a hermetic runtime.
        observed = request.get("observedBaselineInventorySha256")
        if observed is not None:
            import os
            # A closed explicit environment prevents inherited Python, Tcl and
            # dynamic-loader overrides from changing this observed diagnostic.
            os.environ.clear()
            os.environ.update(PATH="/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/tools/yosys/bin:/home/duhaochen/dtco-m2-inputs/paired-common-closure-v4/tools/openroad/bin:/usr/bin:/bin", LC_ALL="C", PYTHONNOUSERSITE="1",
                              PYTHONDONTWRITEBYTECODE="1", HOME=str(Path(args.output).resolve()))
        if observed is not None:
            from verify_paired_baseline import verify as verify_observed
            verify_observed(observed, request.get('commonClosureRoot'))
            from scan_ibex_inputs import verify as verify_file
            helpers = request.get("observedHelpers")
            if not isinstance(helpers, list) or len(helpers) != 4:
                raise ValueError("Four pinned diagnostic helpers are required")
            for helper in helpers:
                verify_file(helper)
        try:
            if bool(args.pdn_lease) != bool(args.pdn_lease_sha256):
                raise ValueError("Complete scheduler PDN lease reference required")
            lease = {"path":args.pdn_lease,"sha256":args.pdn_lease_sha256} if args.pdn_lease else None
            result = execute_native(request, args.output, pdn_lease=lease)
        finally:
            if observed is not None:
                verify_observed(observed, request.get('commonClosureRoot'))
                for helper in helpers:
                    verify_file(helper)
        Path(args.output, "result.json").write_text(json.dumps(result, allow_nan=False, indent=2))
        return 0
    except RouterDrcViolation as error:
        print("Paired Ibex route DRC failed: " + str(error), file=sys.stderr)
        return 42
    except Exception as error:
        print("Paired Ibex failed: " + str(error), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
