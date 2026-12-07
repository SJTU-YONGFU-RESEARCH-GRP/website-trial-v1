#!/usr/bin/env python3
"""Bind the official SKY130 high-density ``dfrtp_1`` source to a 9T ACG input.

The official SKY130 ``sky130_fd_sc_hd__dfrtp_1`` SPICE (Apache-2.0, SkyWater PDK)
is the only source of truth for the transistor topology.  This producer does not
invent or simplify logic: it only

  * maps the official supply/body ports onto the 9T research cell ports
    ``VGND/VNB -> VSS`` and ``VPWR/VPB -> VDD`` and renames ``RESET_B -> RN``
    (active-low reset, unchanged),
  * renames internal nodes to generator-legal identifiers (official names are
    already legal; the mapping is recorded), and
  * normalises the four ``sky130_fd_pr__special_nfet_01v8 w=0.36u`` devices to
    ``sky130_fd_pr__nfet_01v8 w=0.42u`` so the layout does not depend on the
    proprietary ``areaid.sc`` (81/4) special-class marker.  The 0.36 -> 0.42 um
    upsizing is a monotone drive change of one common-source device class and is
    recorded per device; no other device dimension is changed.

Two renderings are written for the same mapped topology because the dimension
conventions differ (see ``DIMENSION_CONTRACT``):

  ``generator/<cell>.sp``  SI-suffixed W/L (``0.42u``) for the native generator,
                           which parses ``u`` as a plain SI suffix (420 nm).
  ``spice/<cell>.sp``      bare numeric W/L (``0.42``) for ngspice replay under
                           the official ``.option scale=1u`` closure, where a
                           ``u`` suffix would be double-scaled.

The original official subcircuit block is also emitted verbatim
(``original/<cell>.sp``) so the same testbench can drive the unmodified source.

CLI:
  dff_official_source.py --source <official .sp> --source-sha256 <hex>
      --cell sky130_fd_sc_hd__dfrtp_1 --output-dir <new absolute dir>
"""
import argparse
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

CELL = "sky130_fd_sc_hd__dfrtp_1"
PORT_ORDER = ["D", "CLK", "RN", "Q", "VDD", "VSS"]
PIN_MAP = {
    "CLK": "CLK", "D": "D", "RESET_B": "RN", "Q": "Q",
    "VGND": "VSS", "VNB": "VSS", "VPWR": "VDD", "VPB": "VDD",
}
DIRECTIONS = {"CLK": "INPUT", "D": "INPUT", "RN": "INPUT", "Q": "OUTPUT",
              "VDD": "POWER", "VSS": "GROUND"}
# Explicit, auditable width normalisation.  Everything not listed is preserved.
WIDTH_NORMALISATION = {
    "X7": ("sky130_fd_pr__special_nfet_01v8", "0.36", "sky130_fd_pr__nfet_01v8", "0.42u"),
    "X9": ("sky130_fd_pr__special_nfet_01v8", "0.36", "sky130_fd_pr__nfet_01v8", "0.42u"),
    "X10": ("sky130_fd_pr__special_nfet_01v8", "0.36", "sky130_fd_pr__nfet_01v8", "0.42u"),
    "X14": ("sky130_fd_pr__special_nfet_01v8", "0.36", "sky130_fd_pr__nfet_01v8", "0.42u"),
}
DIMENSION_CONTRACT = {
    "official": "numeric SPICE token with u suffix evaluated under .option scale=1u (150000u -> 0.15 before scale -> 150 nm)",
    "generator": "native generator parses SI suffix directly (0.42u -> 420 nm); no global scale",
    "spiceReplay": "bare numeric micrometres under the teaching model closure .option scale=1u (0.42 -> 420 nm); a u suffix here would double-scale",
}
DIM_U = re.compile(r"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)u\Z", re.I)
ID = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*\Z")


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    return sha_bytes(Path(path).read_bytes())


def extract_subckt(text, name):
    """Return the verbatim official subcircuit block for ``name``."""
    pattern = r"(?im)^\.subckt\s+" + re.escape(name) + r"\s+[^\n]*\n.*?^\.ends(?:[ \t]+[^\n]*)?[ \t]*$"
    found = list(re.finditer(pattern, text, re.S | re.M | re.I))
    if len(found) != 1:
        raise ValueError("official subcircuit missing or ambiguous")
    return found[0].group() + "\n"


def parse_block(block, name):
    lines = block.splitlines()
    head = lines[0].split()
    if len(head) < 3 or head[0].lower() != ".subckt" or head[1] != name:
        raise ValueError("invalid subcircuit header")
    source_ports = head[2:]
    if set(source_ports) != set(PIN_MAP):
        raise ValueError("unexpected official port set: " + " ".join(source_ports))
    devices = []
    ended = False
    for line in lines[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            continue
        words = stripped.split()
        if words[0].lower() == ".ends":
            ended = True
            break
        if len(words) != 8 or not words[0].upper().startswith("X"):
            raise ValueError("unsupported official transistor line: " + line)
        inst, nodes, model, params = words[0], words[1:5], words[5], words[6:]
        values = {}
        for param in params:
            key, _, value = param.partition("=")
            if key.lower() not in ("w", "l") or key.lower() in values:
                raise ValueError("unsupported parameter in " + line)
            values[key.lower()] = value
        if set(values) != {"w", "l"}:
            raise ValueError("missing W/L in " + line)
        for node in nodes:
            if not ID.fullmatch(node):
                raise ValueError("node outside generator alphabet: " + node)
        devices.append({"instance": inst, "nodes": nodes, "model": model, "w": values["w"], "l": values["l"]})
    if not ended or not devices:
        raise ValueError("incomplete subcircuit")
    return source_ports, devices


def mapped_device(device):
    inst = device["instance"]
    src_model, src_w = device["model"], device["w"]
    if inst in WIDTH_NORMALISATION:
        expect = WIDTH_NORMALISATION[inst]
        src_w_um = float(DIM_U.match(src_w).group(1)) if DIM_U.fullmatch(src_w) else None
        if (src_model, src_w_um) != (expect[0], float(expect[1])):
            raise ValueError(f"{inst}: source device differs from normalisation contract")
        dst_model, dst_w = expect[2], expect[3]
    else:
        dst_model, dst_w = src_model, src_w
    if not DIM_U.fullmatch(src_w) or not DIM_U.fullmatch(device["l"]):
        raise ValueError(f"{inst}: official dimension must carry the u suffix")
    nodes = [PIN_MAP.get(node, node) for node in device["nodes"]]
    if len(set(nodes)) < 3:
        raise ValueError(f"{inst}: body collapse produced a degenerate device")
    src_w_um = float(DIM_U.match(src_w).group(1))
    dst_w_um = float(DIM_U.match(dst_w).group(1))
    l_um = float(DIM_U.match(device["l"]).group(1))
    return {
        "instance": inst,
        "sourceModel": src_model,
        "sourceNodes": device["nodes"],
        "sourceWUm": src_w_um,
        "sourceLUm": l_um,
        "generatorModel": dst_model,
        "generatorNodes": nodes,
        "generatorWUm": dst_w_um,
        "generatorLUm": l_um,
        "renormalised": (src_model, src_w) != (dst_model, dst_w),
        "normalisationReason": (
            "special_nfet_01v8 (areaid.sc proprietary class) -> standard nfet_01v8 with .36u -> .42u "
            "monotone drive upsizing so the layout has no special-class width dependency"
            if (src_model, src_w) != (dst_model, dst_w) else None),
    }


def render(devices, flavour):
    lines = [".subckt " + CELL + " " + " ".join(PORT_ORDER)]
    lines.append("*.PININFO " + " ".join(
        p + ":" + ("B" if DIRECTIONS[p] in ("POWER", "GROUND") else DIRECTIONS[p][0]) for p in PORT_ORDER))
    for device in devices:
        w = device["generatorWUm"]
        l = device["generatorLUm"]
        if flavour == "generator":
            w_token, l_token = format(w, "g") + "u", format(l, "g") + "u"
        elif flavour == "spice":
            w_token, l_token = format(w, "g"), format(l, "g")
        else:
            raise ValueError("unknown flavour")
        lines.append(" ".join([device["instance"], *device["generatorNodes"],
                               device["generatorModel"], "w=" + w_token, "l=" + l_token]))
    lines.append(".ends " + CELL)
    return "\n".join(lines) + "\n"


def render_original_replay(source_ports, source_devices):
    """Official topology, official port interface, numeric W/L for scale=1u replay.

    The verbatim official block keeps ``u``-suffixed dimensions that are correct
    only when no global scale is applied; the retained teaching model closure
    sets ``.option scale=1u``, so a faithful replay must divide the micrometre
    tokens down to bare numeric micrometres.  Model identifiers, ports, widths
    and topology are unchanged from the official source.
    """
    lines = [".subckt " + CELL + " " + " ".join(source_ports)]
    lines.append("*.PININFO " + " ".join(
        p + ":" + ("B" if p in ("VGND", "VNB", "VPWR", "VPB") else
                   "O" if p == "Q" else "I") for p in source_ports))
    for device in source_devices:
        w_token = format(float(DIM_U.match(device["w"]).group(1)), "g")
        l_token = format(float(DIM_U.match(device["l"]).group(1)), "g")
        lines.append(" ".join([device["instance"], *device["nodes"], device["model"],
                               "w=" + w_token, "l=" + l_token]))
    lines.append(".ends " + CELL)
    return "\n".join(lines) + "\n"


def produce(source_path, expected_sha, cell, output_dir):
    source_path = Path(source_path).resolve()
    data = source_path.read_bytes()
    actual_sha = sha_bytes(data)
    if expected_sha and actual_sha != expected_sha:
        raise ValueError(f"source sha256 mismatch: {actual_sha} != {expected_sha}")
    out = Path(output_dir)
    if not out.is_absolute() or out.exists():
        raise ValueError("new absolute output directory required")
    text = data.decode("ascii")
    block = extract_subckt(text, cell)
    source_ports, source_devices = parse_block(block, cell)
    devices = [mapped_device(device) for device in source_devices]
    generator = render(devices, "generator")
    spice = render(devices, "spice")
    original_replay = render_original_replay(source_ports, source_devices)
    renders = {
        "generator/" + cell + ".sp": generator,
        "spice/" + cell + ".sp": spice,
        "original/" + cell + ".sp": block,
        "originalReplay/" + cell + ".sp": original_replay,
    }
    tmp = Path(tempfile.mkdtemp(prefix=".dff-source-", dir=out.parent))
    try:
        for relative, body in renders.items():
            target = tmp / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
        evidence = {
            "schemaVersion": "acg.m02-dff-official-source.v1",
            "cell": cell,
            "source": {"path": str(source_path), "sha256": actual_sha, "license": "Apache-2.0 (SkyWater PDK)"},
            "sourceSubcircuit": {"ports": source_ports, "deviceCount": len(source_devices),
                                 "blockSha256": sha_bytes(block.encode())},
            "portMap": PIN_MAP,
            "outputPorts": PORT_ORDER,
            "directions": DIRECTIONS,
            "widthNormalisation": {inst: {"fromModel": v[0], "fromWUm": float(v[1]),
                                          "toModel": v[2], "toWUm": float(DIM_U.match(v[3]).group(1))}
                                   for inst, v in WIDTH_NORMALISATION.items()},
            "dimensionContract": DIMENSION_CONTRACT,
            "devices": devices,
            "renders": {relative: sha_bytes(body.encode()) for relative, body in renders.items()},
            "transistorCount": len(devices),
            "models": sorted({device["generatorModel"] for device in devices}),
            "eligibility": {
                "eligibleForGeneratedLayout": True,
                "eligibleForFunctionalReplay": True,
                "note": "Mapped topology only; layout, PV and PEX are produced separately and are not implied here.",
            },
        }
        (tmp / "mapping.json").write_text(json.dumps(evidence, indent=2) + "\n")
        tmp.rename(out)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return evidence


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--source-sha256", default="")
    parser.add_argument("--cell", default=CELL)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    evidence = produce(args.source, args.source_sha256, args.cell, args.output_dir)
    print(json.dumps({"cell": evidence["cell"], "transistors": evidence["transistorCount"],
                      "renders": evidence["renders"]}, indent=2))


if __name__ == "__main__":
    main()
