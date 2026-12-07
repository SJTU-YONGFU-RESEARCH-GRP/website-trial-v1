#!/usr/bin/env python3
"""Run open SKY130 KLayout checks on one cell; this is not foundry signoff.

Reference MOS X devices are converted to KLayout M devices and dimensions are
scaled explicitly by --reference-scale. The unmodified reference is retained
and hashed. Only simple four-terminal SKY130 MOS reference cells are supported.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

MOS = re.compile(r"(?i)^sky130_fd_pr__(?:n|p)fet_01v8(?:_hvt|_lvt)?$")
NUMBER = re.compile(r"(?i)^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)([munp]?)$")
SUFFIX = {"": 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def value(raw: str) -> float:
    m = NUMBER.fullmatch(raw)
    if not m:
        raise ValueError(f"unsupported SPICE number: {raw}")
    x = float(m[1]) * SUFFIX[m[2].lower()]
    if not math.isfinite(x) or x <= 0:
        raise ValueError("device dimension must be finite and positive")
    return x


def reference(source: str, top: str, scale: float) -> str:
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("reference scale must be finite and positive")
    lines = source.splitlines()
    selected = None
    active = False
    body = []
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("*"):
            continue
        words = s.split()
        if words[0].lower() == ".subckt":
            if active:
                raise ValueError("nested subcircuit")
            active = len(words) >= 3 and words[1].lower() == top.lower()
            if active:
                if selected is not None:
                    raise ValueError("duplicate subcircuit")
                selected = s
            continue
        if words[0].lower() == ".ends":
            active = False
            continue
        if not active:
            continue
        if len(words) != 8 or words[0][0].lower() not in ("x", "m") or not MOS.fullmatch(words[5]):
            raise ValueError("unsupported reference device; require four-terminal SKY130 X/M MOS and W/L")
        params = {}
        for part in words[6:]:
            key, sep, val = part.partition("=")
            if not sep or key.lower() not in ("w", "l") or key.lower() in params:
                raise ValueError("unsupported reference MOS parameters")
            params[key.lower()] = value(val) * scale
        if set(params) != {"w", "l"}:
            raise ValueError("missing MOS W/L")
        body.append("M" + words[0][1:] + " " + " ".join(words[1:6]) +
                    f" w={params['w']:.12g} l={params['l']:.12g}")
    if selected is None or active or not body:
        raise ValueError("missing or unterminated reference cell")
    return "\n".join([selected, *body, ".ends", ""])


def check_named_ports(reference_text: str, extracted_text: str, top: str) -> dict:
    """Require each reference top-level port to name connected extracted MOS terminals.

    Source and drain are interchangeable for this connectivity check. This
    complements LVS and does not establish physical substrate-tap connectivity.
    """
    def parse(text: str) -> tuple[list[str], dict[str, set[str]]]:
        logical = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("*"):
                continue
            if line.startswith("+"):
                if not logical:
                    raise ValueError("orphan SPICE continuation")
                logical[-1] += " " + line[1:].strip()
            else:
                logical.append(line)
        ports = None
        roles: dict[str, set[str]] = {}
        active = False
        ended = False
        for line in logical:
            words = line.split()
            directive = words[0].lower()
            if directive == ".subckt":
                if active:
                    raise ValueError("nested extracted subcircuit")
                if len(words) >= 2 and words[1].lower() == top.lower():
                    if ports is not None:
                        raise ValueError("duplicate extracted top subcircuit")
                    ports = words[2:]
                    if not ports or len({x.casefold() for x in ports}) != len(ports):
                        raise ValueError("empty or duplicate top-level ports")
                    active = True
                continue
            if directive == ".ends":
                if active:
                    active, ended = False, True
                continue
            if not active:
                continue
            if len(words) < 8 or words[0][0].lower() not in ("x", "m") or not MOS.fullmatch(words[5]):
                raise ValueError("unsupported MOS in port connectivity check")
            for node, role in zip(words[1:5], ("sd", "gate", "sd", "bulk")):
                roles.setdefault(node.casefold(), set()).add(role)
        if ports is None or active or not ended:
            raise ValueError("missing or unterminated top subcircuit")
        return ports, roles
    expected, reference_roles = parse(reference_text)
    actual, extracted_roles = parse(extracted_text)
    actual_names = {x.casefold() for x in actual}
    expected_names = {x.casefold() for x in expected}
    missing = [p for p in expected if p.casefold() not in actual_names]
    extra = [p for p in actual if p.casefold() not in expected_names]
    disconnected = [p for p in expected if p.casefold() in actual_names and
                    not reference_roles.get(p.casefold(), set()).issubset(extracted_roles.get(p.casefold(), set()))]
    if any(not reference_roles.get(p.casefold()) for p in expected):
        raise ValueError("reference contains unconnected top-level port")
    return {"pass": not missing and not extra and not disconnected, "expected": expected,
            "missing": missing, "extra": extra, "disconnected": disconnected}


# The helper is embedded in this hashed driver; it reads the original LVSDB
# through KLayout's own parser, without changing the PDK deck or netlist.
_XREF_HELPER = """
require 'json'
db = RBA::LayoutVsSchematic.new
db.read($report)
pairs = []
db.xref.each_circuit_pair do |c|
  next unless c.first && c.second && c.first.name.casecmp($top) == 0 && c.second.name.casecmp($top) == 0
  db.xref.each_pin_pair(c) do |p|
    pairs << [p.first && p.first.name, p.second && p.second.name, p.status.to_s]
  end
end
puts 'ACG_PIN_BINDINGS=' + JSON.generate(pairs)
"""


def check_pin_bindings(klayout: Path, report: Path, top: str, expected: list[str], timeout: int) -> dict:
    """Verify top port correspondence in the actual KLayout cross-reference.

    Symmetric graph automorphisms may select a different equally valid mapping;
    such cases fail closed until constrained matching can prove identity.
    """
    before = sha(report)
    with tempfile.TemporaryDirectory(prefix="acg-lvs-xref-") as tmp:
        helper = Path(tmp) / "check.rb"
        helper.write_text(_XREF_HELPER, encoding="utf8")
        try:
            proc = subprocess.run([str(klayout), "-b", "-r", str(helper), "-rd",
                                   "report=" + str(report.resolve()), "-rd", "top=" + top],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("KLayout pin binding check timed out") from exc
    if proc.returncode or sha(report) != before:
        raise RuntimeError("KLayout pin binding check unavailable or LVSDB changed")
    lines = [x.removeprefix("ACG_PIN_BINDINGS=") for x in proc.stdout.splitlines()
             if x.startswith("ACG_PIN_BINDINGS=")]
    if len(lines) != 1:
        raise RuntimeError("KLayout pin binding result unavailable")
    try:
        pairs = json.loads(lines[0])
        if not isinstance(pairs, list) or any(not isinstance(p, list) or len(p) != 3 or
                not all(isinstance(v, str) and v for v in p) for p in pairs):
            raise ValueError("invalid correspondence")
        seen_a = [p[0].casefold() for p in pairs]
        seen_b = [p[1].casefold() for p in pairs]
        wanted = [p.casefold() for p in expected]
        if (len(set(seen_a)) != len(seen_a) or len(set(seen_b)) != len(seen_b) or
                set(seen_a) != set(wanted) or set(seen_b) != set(wanted)):
            raise ValueError("missing or duplicate top pin correspondence")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("invalid KLayout pin binding result") from exc
    mismatches = [{"layout": a, "reference": b, "status": status} for a, b, status in pairs
                  if a.casefold() != b.casefold() or status != "Match"]
    return {"pass": not mismatches, "pairs": pairs, "mismatches": mismatches,
            "policy": "exact top port correspondence; symmetric alternate mappings fail closed"}


def normalize_extracted(source: str) -> str:
    """KLayout MOS writer uses S G D B; SKY130 subcircuits use D G S B.

    All L/W/AS/AD/PS/PD numbers remain in KLayout micrometre units;
    consumers must apply ngspice .option scale=1u. No geometry is dropped.
    """
    physical = []
    for line in source.splitlines():
        if line.startswith("+"):
            if not physical:
                raise ValueError("orphan SPICE continuation")
            physical[-1] += " " + line[1:].strip()
        else:
            physical.append(line.strip())
    out = ["* Normalized KLayout extraction; requires .option scale=1u"]
    count = 0
    for line in physical:
        if not line or line.startswith("*"):
            continue
        words = line.split()
        if words[0].lower() in (".subckt", ".ends"):
            out.append(line)
            continue
        if not words[0].lower().startswith("m") or len(words) < 8 or not MOS.fullmatch(words[5]):
            raise ValueError("unsupported extracted device")
        params = {}
        for item in words[6:]:
            k, sep, v = item.partition("=")
            k = k.lower()
            if not sep or k not in ("l", "w", "as", "ad", "ps", "pd") or k in params:
                raise ValueError("unsupported extracted parameter")
            try:
                n = float(v)
            except ValueError as exc:
                raise ValueError("invalid extracted parameter") from exc
            if not math.isfinite(n) or n < 0 or (k in ("l", "w") and n == 0):
                raise ValueError("invalid extracted parameter")
            params[k] = v
        if set(params) != {"l", "w", "as", "ad", "ps", "pd"}:
            raise ValueError("missing extracted geometry")
        # KLayout emits source before drain, contrary to SPICE MOS order.
        out.append("X" + words[0][1:] + " " + " ".join((words[3], words[2], words[1], words[4], words[5])) +
                   " " + " ".join(k + "=" + params[k] for k in ("l", "w", "as", "ad", "ps", "pd")))
        count += 1
    if not count or not any(x.lower().startswith(".subckt ") for x in out):
        raise ValueError("no extracted MOS devices")
    return "\n".join(out) + "\n"


def run(cmd: list[str], log: Path, timeout: int) -> int:
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, check=False)
        log.write_text(p.stdout, encoding="utf8")
        return p.returncode
    except subprocess.TimeoutExpired as e:
        log.write_bytes((e.stdout or b"") if isinstance(e.stdout, bytes) else (e.stdout or "").encode())
        raise RuntimeError("KLayout timed out") from e


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--gds", required=True, type=Path)
    a.add_argument("--netlist", required=True, type=Path)
    a.add_argument("--topcell", required=True)
    a.add_argument("--run-dir", required=True, type=Path)
    a.add_argument("--drc-deck", required=True, type=Path)
    a.add_argument("--lvs-deck", required=True, type=Path)
    a.add_argument("--feol-deck", required=True, type=Path)
    a.add_argument("--klayout", required=True, type=Path)
    a.add_argument("--reference-scale", required=True, type=float)
    a.add_argument("--substrate", required=True)
    a.add_argument("--timeout-seconds", type=int, default=180)
    args = a.parse_args()
    args.run_dir.mkdir(parents=True, exist_ok=True)
    if any(args.run_dir.iterdir()):
        print("run directory must be empty", file=sys.stderr)
        return 1
    summary = {"schema_version": 2, "pdk": "sky130", "gds": str(args.gds.resolve()),
               "lvs_netlist": str(args.netlist.resolve()), "topcell": args.topcell,
               "checks": ["drc", "lvs"], "scope": "Open SKY130 KLayout FEOL, BEOL and off-grid rules; not foundry signoff."}
    out = args.run_dir / "pv_summary.json"
    try:
        if args.timeout_seconds <= 0 or not re.fullmatch(r"[\w.$#-]+", args.topcell) or not re.fullmatch(r"[\w.$#-]+", args.substrate):
            raise ValueError("invalid timeout, topcell, or substrate")
        check_top = Path(__file__).resolve().parent / "decks" / "check_single_top.rb"
        inputs = [args.gds, args.netlist, args.drc_deck, args.feol_deck, args.lvs_deck, args.klayout, check_top]
        feol_text = args.feol_deck.read_text()
        if any(flag not in feol_text for flag in ("FEOL    = true # front-end-of-line checks", "BEOL    = true # back-end-of-line checks", "OFFGRID = true # manufacturing grid/angle checks")):
            raise ValueError("second DRC deck must explicitly enable FEOL, BEOL and OFFGRID")
        hashes = {str(p.resolve()): sha(p) for p in inputs}
        summary["input_sha256"] = hashes
        prepared = args.run_dir / "reference.klayout.sp"
        prepared.write_text(reference(args.netlist.read_text(), args.topcell, args.reference_scale))
        drcdb, lvsdb = args.run_dir / "drc.lyrdb", args.run_dir / "lvs.lvsdb"
        extracted = args.run_dir / "extracted.klayout.sp"
        drclog, lvslog = args.run_dir / "drc.log", args.run_dir / "lvs.log"
        base = [str(args.klayout.resolve()), "-b", "-r"]
        rd = lambda key, val: ["-rd", f"{key}={val}"]
        if run(base + [str(check_top)] + rd("input", args.gds.resolve()) + rd("expected", args.topcell), args.run_dir / "topcell.log", args.timeout_seconds):
            raise RuntimeError("GDS must contain exactly the requested top cell")
        decks = []
        for deck_id, deck in (("sky130A_mr", args.drc_deck), ("sky130A_feol", args.feol_deck)):
            report = args.run_dir / (deck_id + ".lyrdb")
            log = args.run_dir / (deck_id + ".log")
            cmd = base + [str(deck.resolve())] + rd("input", args.gds.resolve()) + rd("report", report.resolve())
            if deck_id == "sky130A_mr":
                cmd += rd("top_cell", args.topcell) + rd("feol", "true") + rd("beol", "true") + rd("offgrid", "true")
            rc = run(cmd, log, args.timeout_seconds)
            if rc or not report.is_file():
                raise RuntimeError(f"DRC tool failed: {deck_id}: {rc}")
            root = ET.parse(report).getroot()
            if root.tag != "report-database" or root.find("items") is None:
                raise RuntimeError("invalid DRC report")
            markers = len(root.findall("./items/item"))
            decks.append({"id": deck_id, "deck_sha256": sha(deck), "report": str(report.resolve()),
                          "report_sha256": sha(report), "log": str(log.resolve()), "marker_count": markers,
                          "status": "PASS" if markers == 0 else "FAIL", "groups": ["FEOL", "BEOL", "OFFGRID"]})
        drcdb = args.run_dir / "drc-coverage.json"
        drcdb.write_text(json.dumps({"coverage_schema": "sky130.open-pdk-drc.v2", "gds_sha256": sha(args.gds), "decks": decks}, indent=2, sort_keys=True) + "\n")
        markers = sum(item["marker_count"] for item in decks)
        summary["drc"] = {"pass": markers == 0, "status": "PASS" if markers == 0 else "FAIL",
                          "exit_code": 0, "report": str(drcdb.resolve()), "marker_count": markers,
                          "gds_sha256": sha(args.gds), "coverage_schema": "sky130.open-pdk-drc.v2", "decks": decks}
        rc = run(base + [str(args.lvs_deck.resolve())] + rd("input", args.gds.resolve()) +
                 rd("schematic", prepared.resolve()) + rd("report", lvsdb.resolve()) +
                 rd("target_netlist", extracted.resolve()) + rd("lvs_sub", args.substrate) + rd("thr", "2"),
                 lvslog, args.timeout_seconds)
        log = lvslog.read_text()
        matched = "INFO : Congratulations! Netlists match." in log
        mismatched = "ERROR : Netlists don't match" in log
        if not lvsdb.is_file() or not extracted.is_file() or not ((rc == 0 and matched and not mismatched) or (rc != 0 and mismatched and not matched)):
            raise RuntimeError("LVS result or required output unavailable")
        port_check = check_named_ports(prepared.read_text(), extracted.read_text(), args.topcell)
        binding = (check_pin_bindings(args.klayout, lvsdb, args.topcell, port_check["expected"], args.timeout_seconds)
                   if matched and port_check["pass"] else {"pass": False, "status": "not evaluated"})
        matched = matched and port_check["pass"] and binding["pass"]
        if matched:
            normalized = args.run_dir / "extracted.ngspice.sp"
            normalized.write_text(normalize_extracted(extracted.read_text()))
            evidence = {"schemaVersion": "acg.extracted-spice.v1", "tool": "KLayout",
                        "status": "PASS", "gdsSha256": sha(args.gds),
                        "extractedNetlistSha256": sha(normalized),
                        "extractor": {"path": str(args.lvs_deck.resolve()), "sha256": sha(args.lvs_deck)},
                        "technology": {"path": str(args.lvs_deck.resolve()), "sha256": sha(args.lvs_deck)},
                        "rawExtractedNetlist": {"path": str(extracted.resolve()), "sha256": sha(extracted)},
                        "normalization": {"path": str(Path(__file__).resolve()), "sha256": sha(Path(__file__))},
                        "spiceScale": "1u", "extractionScope": "device-only", "parasiticsIncluded": False, "referenceSha256": sha(args.netlist)}
            (args.run_dir / "extraction-evidence.json").write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
        summary["lvs"] = {"pass": matched, "status": "PASS" if matched else "FAIL",
                          "exit_code": rc, "report": str(lvsdb.resolve()), "extracted": str(extracted.resolve()),
                          "log": str(lvslog.resolve()), "named_ports": port_check, "pin_bindings": binding}
        if any(sha(Path(path)) != digest for path, digest in hashes.items()):
            raise RuntimeError("input changed during verification")
        summary["output_sha256"] = {str(p.resolve()): sha(p) for p in (prepared, drcdb, lvsdb, extracted, lvslog)}
    except (OSError, ValueError, RuntimeError, ET.ParseError) as error:
        for check in ("drc", "lvs"):
            if check not in summary:
                summary[check] = {"pass": False, "status": "TOOL_ERROR", "exit_code": 1, "error": str(error)}
        # Invalidate all results when the input provenance cannot be trusted.
        if "changed during" in str(error):
            for check in ("drc", "lvs"):
                summary[check] = {"pass": False, "status": "TOOL_ERROR", "exit_code": 1, "error": str(error)}
    summary["pass"] = all(summary[c]["pass"] for c in ("drc", "lvs"))
    summary["overall_status"] = "PASS" if summary["pass"] else (
        "TOOL_ERROR" if any(summary[c]["status"] == "TOOL_ERROR" for c in ("drc", "lvs")) else "FAIL")
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
