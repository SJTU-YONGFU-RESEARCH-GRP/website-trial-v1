#!/usr/bin/env python3
"""Real LEF / PV / PEX hand-off for the natively generated 9T dfrtp_1 layout.

Executes the platform's real research toolchain on a generated GDS, in the same
order the platform's native plan uses:

  1. LEF   - the pinned research KLayout image runs ``scripts/acg_cellgen/lef_writer.py``
             with an explicit provisional LEF profile;
  2. PV    - the pinned image runs the pinned ``pv_sky130.py`` driver against the
             pinned SKY130 PDK, the MR DRC deck, the FEOL deck and the LVS deck;
  3. PEX   - the platform-bound KPEX driver produces a parasitic-RC netlist.

Every process is executed for real, with full argv, exit code and wall time
recorded; all inputs and outputs are retained with SHA256.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

REPO = Path("/home/duhaochen/website-trial-v1")
GRAPH = "/home/duhaochen/.local/share/containers/storage"
RUNROOT = "/tmp/codex-podman-runtime/containers"
IMAGE = "sha256:44122268c1424977b827c42f4dc512a13e0e1b8c94cd216b8b16d52bf50ac91b"
PDK_ROOT = "/home/duhaochen/dtco-m2-inputs/container-diagnostic/inputs/pdk"
LAYER_MAP = REPO / "scripts/acg_cellgen/layer_maps/sky130_research_v2.json"
LEF_WRITER = REPO / "scripts/acg_cellgen/lef_writer.py"
PV_DRIVER = REPO / "scripts/acg_cellgen/pv_sky130.py"
FEOL_DECK = REPO / "scripts/acg_cellgen/decks/sky130A-feol.lydrc"
TOP_CHECK = REPO / "scripts/acg_cellgen/decks/check_single_top.rb"
V5 = Path("/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5")
PEX_TEMPLATE = V5 / "9t-tiehi/pex-template.json"
PEX_DRIVER = Path("/home/duhaochen/dtco-m2-inputs/pex-golden/frozen-sources/1d2870da4040179c500ad8248c577d012981262e9ba5856b7ffc72c306160c03/pex_kpex.py")
PEX_INTERPRETER = "/home/duhaochen/dtco-m2-inputs/pex-tools/venv-0305/bin/python"
PEX_DRIVER_SHA = "1d2870da4040179c500ad8248c577d012981262e9ba5856b7ffc72c306160c03"
PEX_TEMPLATE_SHA = "bdcf773e48cc532ecb3bb59e67fb6afc87b7f80904b2e5c7cbaafe686c62196f"


def sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ref(path):
    return {"path": str(path), "sha256": sha_file(path)}


def run(argv, cwd, timeout, env=None):
    started = time.time()
    try:
        process = subprocess.run(argv, cwd=cwd, text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=timeout,
                                 env={**os.environ, **(env or {})})
        output, code = process.stdout, process.returncode
    except subprocess.TimeoutExpired as error:
        output, code = str(error.stdout or ""), 124
    return {"argv": argv, "exitCode": code, "elapsedSeconds": round(time.time() - started, 3),
            "output": output}


def run_detached(argv, cwd, timeout, env=None):
    """The frozen KPEX driver refuses to run without its own driver process group."""
    started = time.time()
    process = subprocess.Popen(argv, cwd=cwd, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, env={**os.environ, **(env or {})},
                               start_new_session=True)
    try:
        output, _ = process.communicate(timeout=timeout)
        code = process.returncode
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, 9)
        except ProcessLookupError:
            pass
        output, code = str(process.communicate()[0] or ""), 124
    return {"argv": argv, "exitCode": code, "elapsedSeconds": round(time.time() - started, 3),
            "output": output}


def mem_available_kib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    raise SystemExit("cannot read MemAvailable")


def podman(image, workdir, mounts, args, timeout, cwd=None):
    available = mem_available_kib()
    if available < 40 * 1024 * 1024:
        raise SystemExit(f"MemAvailable {available} KiB < 40 GiB floor")
    argv = ["podman", "--root", GRAPH, "--runroot", RUNROOT, "run", "--rm",
            "--memory", "16g", "--memory-swap", "16g", "--pids-limit", "512",
            "--network=none", "--userns=keep-id", "--user", f"{os.getuid()}:{os.getgid()}"]
    for host, container in mounts:
        argv += ["--volume", f"{host}:{container}"]
    argv += [image] + args
    env = {"XDG_RUNTIME_DIR": "/tmp/codex-podman-runtime"}
    return run(argv, cwd or workdir, timeout, env)


def rename_subckt(text, logical, layout):
    lines = text.split("\n")
    starts = [i for i, line in enumerate(lines) if line.strip().lower().startswith(".subckt ")]
    ends = [i for i, line in enumerate(lines) if line.strip().lower().startswith(".ends")]
    if len(starts) != 1 or len(ends) != 1:
        raise SystemExit("netlist must contain exactly one subcircuit")
    start_words = lines[starts[0]].split()
    if start_words[1] != logical:
        raise SystemExit("netlist logical subcircuit mismatch")
    start_words[1] = layout
    lines[starts[0]] = " ".join(start_words)
    end_words = lines[ends[0]].split()
    if len(end_words) > 1:
        end_words[1] = layout
        lines[ends[0]] = " ".join(end_words)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gds", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--netlist", required=True, help="generator-flavour netlist (u-suffixed geometry)")
    parser.add_argument("--topcell", required=True)
    parser.add_argument("--logical-subckt", default=None)
    parser.add_argument("--ports", nargs="+", required=True)
    parser.add_argument("--lef-profile", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--image", default=IMAGE)
    parser.add_argument("--layer-map", default=str(LAYER_MAP))
    parser.add_argument("--composite-boundary", default=None)
    args = parser.parse_args()
    gds, manifest, netlist = Path(args.gds).resolve(), Path(args.manifest).resolve(), Path(args.netlist).resolve()
    layer_map_src = Path(args.layer_map).resolve()
    netlist_text = netlist.read_text()
    logical = args.logical_subckt
    if not logical:
        for line in netlist_text.splitlines():
            if line.strip().lower().startswith(".subckt "):
                logical = line.split()[1]
                break
    if not logical:
        raise SystemExit("cannot determine logical subcircuit")
    profile = json.loads(Path(args.lef_profile).read_text())
    if profile.get("subckt") != logical:
        raise SystemExit("LEF profile subckt mismatch")
    out = Path(args.output_dir)
    if not out.is_absolute() or out.exists():
        raise SystemExit("new absolute output directory required")
    out.mkdir(parents=True)
    receipt = {
        "schemaVersion": "acg.m02-dff-official-physical.v1",
        "scope": "Real research LEF writer, pinned SKY130 PV driver/decks and platform KPEX extraction on a "
                 "natively generated diagnostic GDS. No Liberty, characterization, PPA or foundry signoff.",
        "image": args.image,
        "topcell": args.topcell,
        "ports": args.ports,
        "inputs": {
            "gds": ref(gds), "manifest": ref(manifest), "netlist": ref(netlist),
            "lefProfile": ref(Path(args.lef_profile).resolve()),
            "lefWriter": ref(LEF_WRITER), "layerMap": ref(layer_map_src),
            "pvDriver": ref(PV_DRIVER), "feolDeck": ref(FEOL_DECK), "topCheck": ref(TOP_CHECK),
            "pexTemplate": ref(PEX_TEMPLATE), "pexDriver": ref(PEX_DRIVER),
            "pdkRoot": PDK_ROOT,
        },
        "stages": {},
    }

    # ---------------- LEF ----------------
    lef_dir = out / "lef"
    (lef_dir / "input").mkdir(parents=True)
    (lef_dir / "output").mkdir()
    shutil.copyfile(gds, lef_dir / "input/cell.gds")
    shutil.copyfile(manifest, lef_dir / "input/generation.json")
    shutil.copyfile(netlist, lef_dir / "input/cell.sp")
    layer_map_src = Path(args.layer_map).resolve()
    shutil.copyfile(layer_map_src, lef_dir / "input/lef-layer-map.json")
    request = {
        "netlist": "/work/input/cell.sp", "subckt": logical,
        "gds": "/work/input/cell.gds", "manifest": "/work/input/generation.json",
        "layerMap": "/work/input/lef-layer-map.json",
        "lef": "/work/output/cell.lef", "evidence": "/work/output/lef-evidence.json",
        "siteWidthNm": profile["siteWidthNm"], "siteHeightNm": profile["siteHeightNm"],
        "rowCount": profile["rowCount"], "pins": profile["pins"],
    }
    mounts = [(lef_dir, "/work"), (REPO, "/repo")]
    if args.composite_boundary:
        boundary = Path(args.composite_boundary).resolve()
        request["compositeBoundary"] = "/work/input/composite-boundary.json"
        shutil.copyfile(boundary, lef_dir / "input/composite-boundary.json")
    (lef_dir / "input/lef-request.json").write_text(json.dumps(request, indent=2) + "\n")
    lef_run = podman(args.image, lef_dir, mounts,
                     ["/usr/bin/klayout", "-b", "-r", "/repo/scripts/acg_cellgen/lef_writer.py",
                      "-rd", "request=/work/input/lef-request.json"], 600)
    (lef_dir / "run.log").write_text(lef_run["output"])
    lef = lef_dir / "output/cell.lef"
    lef_evidence = lef_dir / "output/lef-evidence.json"
    receipt["stages"]["lef"] = {
        "exitCode": lef_run["exitCode"], "elapsedSeconds": lef_run["elapsedSeconds"],
        "request": ref(lef_dir / "input/lef-request.json"),
        "log": ref(lef_dir / "run.log"),
        "lef": ref(lef) if lef.is_file() else None,
        "evidence": ref(lef_evidence) if lef_evidence.is_file() else None,
        "pass": lef_run["exitCode"] == 0 and lef.is_file(),
    }

    # ---------------- PV ----------------
    pv_dir = out / "pv"
    (pv_dir / "input" / "decks").mkdir(parents=True)
    shutil.copyfile(gds, pv_dir / "input/cell.gds")
    (pv_dir / "input/cell.sp").write_text(rename_subckt(netlist_text, logical, args.topcell))
    shutil.copyfile(PV_DRIVER, pv_dir / "input/pv_sky130.py")
    shutil.copyfile(FEOL_DECK, pv_dir / "input/decks/sky130A-feol.lydrc")
    shutil.copyfile(TOP_CHECK, pv_dir / "input/decks/check_single_top.rb")
    pv_args = ["/usr/bin/python3", "/work/input/pv_sky130.py",
               "--gds", "/work/input/cell.gds", "--netlist", "/work/input/cell.sp",
               "--topcell", args.topcell, "--run-dir", "/work/output/pv",
               "--drc-deck", "/pdk/libs.tech/klayout/drc/sky130A_mr.drc",
               "--feol-deck", "/work/input/decks/sky130A-feol.lydrc",
               "--lvs-deck", "/pdk/libs.tech/klayout/lvs/sky130.lvs",
               "--klayout", "/usr/bin/klayout", "--reference-scale", "1",
               "--substrate", "VSS", "--timeout-seconds", "300"]
    pv_run = podman(args.image, pv_dir, [(pv_dir, "/work"), (PDK_ROOT, "/pdk:ro")], pv_args, 900)
    (pv_dir / "run.log").write_text(pv_run["output"])
    summary = pv_dir / "output/pv/pv_summary.json"
    summary_data = json.loads(summary.read_text()) if summary.is_file() else None
    receipt["stages"]["pv"] = {
        "exitCode": pv_run["exitCode"], "elapsedSeconds": pv_run["elapsedSeconds"],
        "argv": pv_args, "log": ref(pv_dir / "run.log"),
        "summary": ref(summary) if summary.is_file() else None,
        "summaryData": summary_data,
        "pass": pv_run["exitCode"] == 0 and bool(summary_data) and summary_data.get("pass") is True,
    }

    # ---------------- PEX ----------------
    if not receipt["stages"]["lef"]["pass"] or not receipt["stages"]["pv"]["pass"]:
        receipt["stages"]["pex"] = {"ran": False, "reason": "LEF or PV did not pass"}
    else:
        if sha_file(PEX_DRIVER) != PEX_DRIVER_SHA or sha_file(PEX_TEMPLATE) != PEX_TEMPLATE_SHA:
            raise SystemExit("PEX toolchain binding differs from the pinned hashes")
        pex_dir = out / "pex"
        pex_dir.mkdir()
        template = json.loads(PEX_TEMPLATE.read_text())
        request = {**template, "gds": ref(gds), "cell": args.topcell,
                   "ports": args.ports, "substrateNet": "VSS"}
        request_path = pex_dir / "pex-request.json"
        request_path.write_text(json.dumps(request, indent=2) + "\n")
        pex_run = run_detached([PEX_INTERPRETER, str(PEX_DRIVER), "--input", str(request_path),
                                "--output", str(pex_dir / "output"), "--timeout", "600"],
                               pex_dir, 900)
        (pex_dir / "run.log").write_text(pex_run["output"])
        extracted = pex_dir / "output/extracted.rc.spice"
        extraction_evidence = pex_dir / "output/extraction-evidence.json"
        evidence_data = json.loads(extraction_evidence.read_text()) if extraction_evidence.is_file() else None
        receipt["stages"]["pex"] = {
            "exitCode": pex_run["exitCode"], "elapsedSeconds": pex_run["elapsedSeconds"],
            "argv": pex_run["argv"], "log": ref(pex_dir / "run.log"),
            "request": ref(request_path),
            "extracted": ref(extracted) if extracted.is_file() else None,
            "extractionEvidence": ref(extraction_evidence) if extraction_evidence.is_file() else None,
            "extractionPass": bool(evidence_data) and evidence_data.get("status") == "PASS",
            "pass": pex_run["exitCode"] == 0 and extracted.is_file() and bool(evidence_data)
                    and evidence_data.get("status") == "PASS",
        }

    (out / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({stage: {"pass": data.get("pass"), "exit": data.get("exitCode"),
                              "seconds": data.get("elapsedSeconds")}
                      for stage, data in receipt["stages"].items()}, indent=2))
    if not all(data.get("pass") for data in receipt["stages"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
