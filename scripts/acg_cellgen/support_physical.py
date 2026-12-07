#!/usr/bin/env python3
"""Restricted SKY130 filler/tap physical check; never a standalone LVS."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

IMAGE = "sha256:412b8b51f1d635cea96e970e50e5c72a5bd3047c23ff71c64de68b5cd57bdfe4"
DECKS = {
    "sky130A_mr": "6cbb73fc445eae75e7827a7eaa94d79dd107205dbef28b01c9a15685746919e2",
    "sky130A_feol": "efa5c6c99d43d7311219f4ca62e8ae27d726f816aa967941eac5dffe4d0b7f30",
}
KLAYOUT = "4858d8657c2103308ad68e9e0eb6ed69aa28269ed4a7b4cea0ca77a43667ac2c"
HELPER = Path(__file__).with_name("support_physical_geometry.rb")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked(ref):
    if set(ref) != {"path", "sha256"}:
        raise ValueError("expected path and sha256")
    path = Path(ref["path"])
    if not path.is_absolute() or not path.is_file() or path.is_symlink() or sha(path) != ref["sha256"]:
        raise ValueError("missing or mismatched input: " + str(path))
    return path


def validate_evidence(spec):
    if set(spec) != {"role", "gds", "profile", "summary", "reports"}:
        raise ValueError("invalid input schema")
    if spec["role"] not in ("tap", "filler") or set(spec["reports"]) != set(DECKS):
        raise ValueError("invalid role or reports")
    gds, profile, summary = [checked(spec[k]) for k in ("gds", "profile", "summary")]
    prof = json.loads(profile.read_text())
    assets = prof["assets"]
    if assets["klayout"]["sha256"] != KLAYOUT or assets["drc_deck"]["sha256"] != DECKS["sky130A_mr"] or assets["feol_deck"]["sha256"] != DECKS["sky130A_feol"] or prof["variant"] != "A":
        raise ValueError("profile is not the pinned SKY130 deck/tool policy")
    doc = json.loads(summary.read_text())
    drc = doc["drc"]
    if drc["coverage_schema"] != "sky130.open-pdk-drc.v2" or drc["scope"] != "OPEN_PDK_DRC" or drc["status"] != "PASS" or drc["pass"] is not True or drc["gds_sha256"] != sha(gds):
        raise ValueError("DRC summary does not bind a passing original GDS")
    decks = drc["decks"]
    if len(decks) != 2 or {d["id"] for d in decks} != set(DECKS):
        raise ValueError("exactly two pinned decks required")
    for d in decks:
        report = checked(spec["reports"][d["id"]])
        root = ET.parse(report).getroot()
        if (d["deck_sha256"] != DECKS[d["id"]] or d["status"] != "PASS"
            or d["marker_count"] != 0 or d["report_sha256"] != sha(report)
            or set(d["groups"]) != {"FEOL", "BEOL", "OFFGRID"}
            or root.tag != "report-database" or root.findtext("top-cell") != doc["layout_topcell"]
            or root.find("items") is None or len(root.findall("./items/item"))):
            raise ValueError("invalid DRC report: " + d["id"])
    return gds


def validate(spec, root, runroot):
    gds = validate_evidence(spec)
    helper_digest = sha(HELPER)
    with tempfile.TemporaryDirectory(prefix="support-physical-") as temp:
        work = Path(temp)
        copied = work / "candidate.gds"
        shutil.copyfile(gds, copied)
        if sha(copied) != spec["gds"]["sha256"]:
            raise ValueError("GDS changed while copying")
        cmd = ["podman", "--root", root, "--runroot", runroot, "run", "--rm",
               "--network=none", "--read-only", "--cgroups=disabled", "--tmpfs",
               "/tmp:rw,mode=1777", "-e", "HOME=/tmp", "-e", "SUPPORT_ROLE="+spec["role"],
               "-v", str(copied)+":/input/candidate.gds:ro", "-v", str(HELPER.resolve())+":/geometry.rb:ro",
               "--entrypoint", "klayout", IMAGE, "-b", "-r", "/geometry.rb"]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise ValueError("geometry check failed: " + result.stderr.strip())
        if sha(HELPER) != helper_digest or sha(gds) != spec["gds"]["sha256"]:
            raise ValueError("input or geometry helper changed during validation")
        validate_evidence(spec)
        geometry = json.loads(result.stdout)
        if geometry.get("status") != "PHYSICAL_ONLY" or geometry.get("role") != spec["role"] or geometry.get("top_cell") != json.loads(Path(spec["summary"]["path"]).read_text())["layout_topcell"]:
            raise ValueError("invalid geometry result")
        return {"schema":"acg.sky130.support-physical.v1", "status":"PHYSICAL_ONLY",
                "standalone_lvs":"NOT_PERFORMED", "role":spec["role"], "input":spec,
                "image":IMAGE, "validator_sha256":sha(Path(__file__)), "geometry_helper_sha256":helper_digest, "geometry":geometry}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest")
    parser.add_argument("--podman-root", required=True)
    parser.add_argument("--podman-runroot", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(validate(json.loads(Path(args.manifest).read_text()), args.podman_root, args.podman_runroot), indent=2))
    except (ValueError, KeyError, OSError, ET.ParseError, subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"FAIL", "error":str(exc)}))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
