"""Compare a one-pass route with the same route after recorded CTS rule removals."""
import argparse
import os
from pathlib import Path

from m02_saved_capacity_probe import checked, copy_checkpoint, read, ref, run_stage, save
from m02_paired_clock_rules import terminal_layer_congestion


def trial(baseline, timeout_record, output):
    plan = read(baseline / "inputs.json")
    original = read(baseline / "result.json")
    if checked(original["plan"]) != baseline / "inputs.json":
        raise ValueError("Baseline receipt references a different plan")
    checked(original["nativeLog"])
    for key in ("source", "rails", "capacity", "clockRoutingHook", "script", "executable", "liberty"):
        checked(plan[key])
    timeout = read(timeout_record)
    route_log = checked(timeout["log"])
    previous = read(checked(timeout["inputs"]))
    for key in ("source", "clockRoutingHook", "workDatabase", "constraints", "liberty", "executable"):
        if previous[key]["sha256"] != plan[key]["sha256"]:
            raise ValueError(f"Routing checkpoint mismatch: {key}")
    output.mkdir(parents=True, exist_ok=False)
    old_work = baseline / "work"
    work = output / "work"
    for key in ("workDatabase", "constraints"):
        source = checked(plan[key])
        dest = work / source.relative_to(old_work)
        dest.parent.mkdir(parents=True, exist_ok=True)
        copy_checkpoint(source, dest)
    command = [f"WORK_HOME={work}" if arg.startswith("WORK_HOME=") else arg for arg in plan["command"]]
    rules = Path(__file__).with_name("m02_replay_named_clock_rules.tcl").resolve()
    hook = output / "clock.tcl"
    hook.write_text("source $::env(M02_CLOCK_RANGE_HOOK)\nsource $::env(M02_NAMED_RULE_HOOK)\n")
    env = dict(os.environ, M02_CLOCK_RANGE_HOOK=plan["clockRoutingHook"]["path"],
               M02_NAMED_RULE_HOOK=str(rules), M02_ROUTE_LOG=str(route_log),
               M02_PROBE_RAILS=plan["rails"]["path"], M02_PROBE_CAPACITY=str(hook),
               M02_PROBE_POLICY="full", M02_PROBE_REPORT=str(output / "congestion.rpt"),
               PATH=str(checked(plan["source"]).parent / "locked-bin") + os.pathsep + os.environ["PATH"])
    save(output / "inputs.json", dict(baseline=ref(baseline / "result.json"), timeout=ref(timeout_record),
                                      rules=ref(rules), hook=ref(hook), command=command))
    log = output / "wrapper.log"
    run_stage(command, env, log, 600)
    return validate(output, baseline)


def validate(output, baseline):
    evidence = read(output / "inputs.json")
    if checked(evidence["baseline"]) != baseline / "result.json":
        raise ValueError("Unexpected baseline")
    for key in ("rules", "hook", "timeout"):
        checked(evidence[key])
    original = read(baseline / "result.json")
    log = output / "wrapper.log"
    work = output / "work"
    lines = log.read_text().splitlines()
    if not any(line.startswith("Verified ") for line in lines) or not any(
            line.startswith("M02_CAPACITY_PASS_END ") for line in lines):
        raise ValueError("Missing rule readback or terminal routing status")
    native, = work.glob("logs/**/5_1_grt.log")
    congestion = terminal_layer_congestion(native)
    ends = [line for line in lines if line.startswith("M02_CAPACITY_PASS_END ")]
    overflow = congestion["totalOverflow"] if congestion else 0
    if ends != [f"M02_CAPACITY_PASS_END {int(bool(overflow))}"]:
        raise ValueError("Routing status differs from terminal congestion report")
    if f"M02_CAPACITY_ACCESS {original['savedAccessCount']}" not in lines:
        raise ValueError("Saved pin access differs from baseline")
    warning = "[WARNING GRT-0273] Disabled NDR (to reduce congestion) for net: "
    def removed_by_router(path):
        return [line[len(warning):] for line in path.read_text().splitlines() if line.startswith(warning)]
    save(output / "result.json", dict(baselineRouterRemovals=removed_by_router(checked(original["nativeLog"])),
                                      trialRouterRemovals=removed_by_router(native), inputs=ref(output / "inputs.json"), native=ref(native),
                                      baselineOverflow=original["overflow"], trialOverflow=overflow, congestion=congestion))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("baseline", "timeout_record", "output"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        if checked(read(args.output / "inputs.json")["timeout"]) != args.timeout_record.resolve():
            raise ValueError("Unexpected timeout record")
        validate(args.output.resolve(), args.baseline.resolve())
    else:
        trial(args.baseline.resolve(), args.timeout_record.resolve(), args.output.resolve())
