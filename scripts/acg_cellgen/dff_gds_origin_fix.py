#!/usr/bin/env python3
"""Normalize per-cell GDS origin to the LEF frame and validate (task-42).

Root cause: the composed-assembly merge produced cell GDS whose physical content is
translated by the composite-boundary origin (e.g. +1.89 um x, +3.40 um y) relative to
the emitted LEF ORIGIN 0 0, and it retained the KLayout LEF/DEF-reader "outline"
layer 235/4 (the assembly DEF die frame, e.g. 20 um tall). A finish-stage GDS merge
that instantiates these cells by their LEF origin would therefore misplace every
instance and inherit a large non-physical frame shape.

Minimal fix: for each real source GDS only
  * remove the 235/4 DEF outline frame (recorded, with provenance test), and
  * translate every remaining shape by -composite origin (nm),
then validate origin alignment, DRC/LVS, PEX/post-layout non-degradation, and prove
the merge behaviour with a 2-instance row test (source vs normalized).
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

REPO = Path("/home/duhaochen/website-trial-v1")
WORK = REPO / "work/scratch/dff/cell-gds-origin-fix-v1"
OUT = REPO / "evidence/acg-m02-cell-gds-origin-fix-v1"
PODMAN = "/usr/bin/podman"
GRAPH = "/home/duhaochen/.local/share/containers/storage"
RUNROOT = "/tmp/codex-podman-runtime/containers"
IMAGE = "sha256:44122268c1424977b827c42f4dc512a13e0e1b8c94cd216b8b16d52bf50ac91b"
PDK = "/home/duhaochen/dtco-m2-inputs/container-diagnostic/inputs/pdk"
KLAYOUT = "/usr/bin/klayout"
PEX_DRIVER = Path("/home/duhaochen/dtco-m2-inputs/pex-golden/frozen-sources/"
                  "1d2870da4040179c500ad8248c577d012981262e9ba5856b7ffc72c306160c03/pex_kpex.py")
PEX_INTERPRETER = "/home/duhaochen/dtco-m2-inputs/pex-tools/venv-0305/bin/python"
PEX_TEMPLATE = Path("/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/9t-tiehi/pex-template.json")
RESET_TRACE = REPO / "evidence/acg-m02-dff-official-reset-v1/fallback/functional/positive.trace"
MODELS = Path("/home/duhaochen/dtco-m2-inputs/pex-tools/staged-special-model-restoration/functional-models-v1/models.spice")

CELLS = [
    {
        "key": "dff_reset_compact",
        "gds": REPO / "evidence/acg-m02-dff-compact-reset-v1/assembly/candidate.gds",
        "boundary": REPO / "evidence/acg-m02-dff-compact-reset-v1/assembly/composite-boundary.json",
        "lef": REPO / "evidence/acg-m02-dff-compact-reset-v1/physical/cell.lef",
        "netlist": REPO / "evidence/acg-m02-dff-compact-reset-v1/functional-reference/netlist-flat.sp",
        "topcell": "research_nand_dff_reset_v1",
        "ports": ["D", "CLK", "RN", "Q", "VDD", "VSS"],
        "reference_scale": 1.0,
        "expected_origin_nm": [1890, 3400],
        "translation_nm": [-1890, -3400],
        "expected_size_nm": [101670, 2700],
    },
    {
        "key": "dff_set_wide",
        "gds": REPO / "evidence/acg-m02-dff-fallback-physical-set-v1/assembly/candidate.gds",
        "boundary": REPO / "work/scratch/dff/fallback-set-physical-v1/composite-boundary.json",
        "lef": REPO / "evidence/acg-m02-dff-fallback-physical-set-v1/physical/cell.lef",
        "netlist": REPO / "evidence/acg-m02-dff-fallback-physical-set-v1/functional-reference/netlist-flat.sp",
        "topcell": "research_nand_dff_set_v1",
        "ports": ["D", "CLK", "SN", "Q", "VDD", "VSS"],
        "reference_scale": 1.0,
        "expected_origin_nm": [1890, 3400],
        "translation_nm": [-1890, -3400],
        "expected_size_nm": [217710, 2700],
    },
    {
        "key": "latch",
        "gds": REPO / "evidence/acg-m02-latch-generation-v1/research_hierarchical_latch.gds",
        "boundary": Path("/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-composite-lef-v1/boundary.json"),
        "lef": Path("/home/duhaochen/AI-Core-Workshop/evidence/acg-latch-composite-lef-v1/candidate.lef"),
        "netlist": Path("/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5/"
                        "9t-latch_n/latch-lef-netlist.sp"),
        "topcell": "research_hierarchical_latch",
        "ports": ["D", "GATE_N", "Q", "VDD", "VSS"],
        "reference_scale": 1.0e6,
        "lvs_deck": "/home/duhaochen/AI-Core-Workshop/evidence/acg-bounded-row-latch-cut-aware-independent-pv-v1/input/reference-combine.lvs",
        "expected_origin_nm": [0, 0],
        "translation_nm": [0, 0],
        "expected_size_nm": [54630, 2700],
    },
]

NORMALIZE_SCRIPT = r'''
import pya, json, hashlib, re
CFG = json.loads(r"""__CONFIG__""")
gds = CFG['gds']; out = CFG['out']; audit_path = CFG['audit']
origin = CFG['origin_nm']; lef_path = CFG['lef']; top_expected = CFG['topcell']
remove = {tuple(x) for x in CFG['remove_layers']}

def sha(p):
    return hashlib.sha256(open(p, 'rb').read()).hexdigest()

def layer_inventory(layout, cell):
    inv = {}
    for ix in layout.layer_indexes():
        info = layout.get_info(ix); key = f'{info.layer}/{info.datatype}'
        shapes = list(cell.shapes(ix).each())
        texts = [(str(s.text.string), s.text.trans.disp.x, s.text.trans.disp.y)
                 for s in shapes if s.is_text()]
        region = pya.Region(cell.begin_shapes_rec(ix))
        inv[key] = {'count': len(shapes), 'texts': texts,
                    'bbox': None if region.is_empty() else
                    [region.bbox().left, region.bbox().bottom, region.bbox().right, region.bbox().top]}
    return inv

layout = pya.Layout(); layout.read(gds); top = layout.top_cell()
before = {'topcell': top.name, 'dbuUm': layout.dbu, 'inventory': layer_inventory(layout, top)}
removed = {}
for ix in layout.layer_indexes():
    info = layout.get_info(ix); key = (info.layer, info.datatype)
    if key in remove:
        count = 0
        for cell in layout.each_cell():
            for shape in list(cell.shapes(ix).each()):
                shape.delete(); count += 1
        removed[str(key)] = count
# translate the cell content (nm values in config; nm -> dbu via dbu_um*1000)
dbu_in_nm = layout.dbu * 1000.0
translation = CFG.get('translation_nm') or [0, 0]
translation_dbu = [int(round(translation[0] / dbu_in_nm)), int(round(translation[1] / dbu_in_nm))]
old_name = top.name
tmp = layout.create_cell('__origin_norm_tmp__')
tmp.insert(pya.CellInstArray(top.cell_index(), pya.Trans(translation_dbu[0], translation_dbu[1])))
tmp.flatten(True)
layout.rename_cell(tmp.cell_index(), old_name)
top = layout.top_cell()
layout.write(out)
after = {'topcell': top.name, 'dbuUm': layout.dbu, 'inventory': layer_inventory(layout, top)}

# LEF alignment: parse pins, check each GDS port text point against the pin geometry.
lef_text = open(lef_path).read().splitlines()
lef_size = None; lef_origin = [0, 0]; pins = {}; owner = None; layer = None
for line in lef_text:
    s = line.strip()
    m = re.fullmatch(r'MACRO\s+(\S+)', s)
    if m: owner = None; continue
    if s.startswith('ORIGIN'):
        nums = re.findall(r'-?\d+(?:\.\d+)?', s); lef_origin = [float(nums[0]), float(nums[1])]
    if s.startswith('SIZE ') and 'BY' in s:
        nums = re.findall(r'\d+(?:\.\d+)?', s); lef_size = [float(nums[0]), float(nums[1])]
    m = re.fullmatch(r'PIN\s+(\S+)', s)
    if m: owner = m.group(1); pins.setdefault(owner, []); continue
    m = re.fullmatch(r'LAYER\s+(\S+)\s*;', s)
    if m: layer = m.group(1); continue
    m = re.fullmatch(r'(RECT|POLYGON)\s+([-\d.\s]+)\s*;', s)
    if m and owner:
        nums = [float(x) for x in m.group(2).split()]
        if m.group(1) == 'RECT':
            pins[owner].append([nums[0], nums[1], nums[2], nums[3]])
        else:
            xs = nums[0::2]; ys = nums[1::2]
            pins[owner].append([min(xs), min(ys), max(xs), max(ys)])
dbu_um = layout.dbu
lef_pin_regions = {}
for name, boxes in pins.items():
    region = pya.Region()
    for b in boxes:
        region += pya.Region(pya.DBox(b[0], b[1], b[2], b[3]).to_itype(dbu_um))
    lef_pin_regions[name] = region

def check_texts(inv, shift_nm):
    results = {}
    for key, entry in inv.items():
        for text, x, y in entry['texts']:
            if text not in lef_pin_regions: continue
            point = pya.Point(int(round((x + shift_nm[0] / 1000.0) / dbu_um)),
                              int(round((y + shift_nm[1] / 1000.0) / dbu_um)))
            pg = pya.Region(pya.Box(point.x, point.y, point.x + 1, point.y + 1))
            results.setdefault(text, []).append(bool(not (pg - lef_pin_regions[text]).is_empty() or not (pg & lef_pin_regions[text]).is_empty()))

# pre content was offset: label - origin should land on the LEF pin; post label should already land on it
origin_dbu = [origin[0] / dbu_in_nm, origin[1] / dbu_in_nm]
pre_aligned = {}
for key, entry in before['inventory'].items():
    for text, x, y in entry['texts']:
        if text in lef_pin_regions:
            point = pya.Point(int(round(x - origin_dbu[0])), int(round(y - origin_dbu[1])))
            pg = pya.Region(pya.Box(point.x, point.y, point.x + 1, point.y + 1))
            pre_aligned.setdefault(text, []).append(bool((pg & lef_pin_regions[text]).area() > 0))
post_aligned = {}
for key, entry in after['inventory'].items():
    for text, x, y in entry['texts']:
        if text in lef_pin_regions:
            point = pya.Point(int(round(x)), int(round(y)))
            pg = pya.Region(pya.Box(point.x, point.y, point.x + 1, point.y + 1))
            post_aligned.setdefault(text, []).append(bool((pg & lef_pin_regions[text]).area() > 0))

lef_size_nm = [lef_size[0] * 1000.0, lef_size[1] * 1000.0] if lef_size else None
post_bbox = None
for key, entry in after['inventory'].items():
    if key in removed or entry['bbox'] is None: continue
    bb = entry['bbox']
    post_bbox = bb if post_bbox is None else [min(post_bbox[0], bb[0]), min(post_bbox[1], bb[1]),
                                               max(post_bbox[2], bb[2]), max(post_bbox[3], bb[3])]
outside = []
if post_bbox and lef_size_nm:
    for key, entry in after['inventory'].items():
        if key in removed or entry['bbox'] is None: continue
        bb = entry['bbox']
        if bb[0] < 0 or bb[1] < 0 or bb[2] > lef_size_nm[0] or bb[3] > lef_size_nm[1]:
            outside.append({'layer': key, 'bboxDbu': bb})

audit = {
    'schemaVersion': 'acg.cell-gds-origin-normalization.v1',
    'source': {'path': gds, 'sha256': sha(gds)},
    'output': {'path': out, 'sha256': sha(out)},
    'topcellExpected': top_expected, 'topcellBefore': before['topcell'], 'topcellAfter': after['topcell'],
    'dbuUm': layout.dbu,
    'translationDbu': translation_dbu,
    'translationNm': [translation_dbu[0] * layout.dbu * 1000.0, translation_dbu[1] * layout.dbu * 1000.0],
    'removedLayers': removed,
    'before': before, 'after': after,
    'lef': {'path': lef_path, 'sha256': sha(lef_path), 'sizeNm': lef_size_nm, 'originDbu': lef_origin,
            'pinCount': len(lef_pin_regions)},
    'originAlignment': {'preShiftLabelMinusOriginOnPin': pre_aligned, 'postShiftLabelOnPin': post_aligned,
                        'preShiftAllPass': all(all(v) for v in pre_aligned.values()) if pre_aligned else None,
                        'postShiftAllPass': all(all(v) for v in post_aligned.values()) if post_aligned else None},
    'postContentBboxDbu': post_bbox,
    'layersWithGeometryOutsideLefBoundary': outside,
    'bboxEqualsLefSize': (post_bbox is not None and lef_size_nm is not None
                          and post_bbox == [0, 0, int(round(lef_size_nm[0] / layout.dbu)),
                                            int(round(lef_size_nm[1] / layout.dbu))]),
}
open(audit_path, 'w').write(json.dumps(audit, indent=2) + '\n')
print(json.dumps({'key': CFG['key'], 'translationNm': audit['translationNm'],
                  'removed': removed, 'preShiftAllPass': audit['originAlignment']['preShiftAllPass'],
                  'postShiftAllPass': audit['originAlignment']['postShiftAllPass'],
                  'postContentBboxDbu': post_bbox, 'outsideLayerCount': len(outside)}))
'''


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ref(path):
    return {"path": str(path), "sha256": sha(path)}


def mem_available_kib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    raise SystemExit("cannot read MemAvailable")


def run_limited(argv, cwd, timeout, env=None, memory_ulimit_kib=12582912):
    available = mem_available_kib()
    if available < 40 * 1024 * 1024:
        raise SystemExit(f"MemAvailable {available} KiB < 40 GiB floor")
    process = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, start_new_session=True, env={**os.environ, **(env or {})})
    timed = False
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        output, _ = process.communicate()
    return {"argv": argv, "exitCode": process.returncode, "timedOut": timed, "output": output or ""}


def podman(workdir, mounts, args, timeout):
    argv = [PODMAN, "--root", GRAPH, "--runroot", RUNROOT, "run", "--rm",
            "--memory", "16g", "--memory-swap", "16g", "--pids-limit", "512",
            "--network=none", "--userns=keep-id", "--user", f"{os.getuid()}:{os.getgid()}"]
    for host, container in mounts:
        argv += ["--volume", f"{host}:{container}"]
    argv += [IMAGE] + args
    return run_limited(argv, workdir, timeout, {"XDG_RUNTIME_DIR": "/tmp/codex-podman-runtime"})


def run_pv(work, cell, gds, netlist, label=None):
    run_dir = work / "pv" / (label or cell["key"])
    shutil.rmtree(run_dir, ignore_errors=True)
    (run_dir / "input" / "decks").mkdir(parents=True)
    shutil.copyfile(gds, run_dir / "input" / "cell.gds")
    shutil.copyfile(netlist, run_dir / "input" / "cell.sp")
    shutil.copyfile(REPO / "scripts/acg_cellgen/pv_sky130.py", run_dir / "input/pv_sky130.py")
    shutil.copyfile(REPO / "scripts/acg_cellgen/decks/sky130A-feol.lydrc", run_dir / "input/decks/sky130A-feol.lydrc")
    shutil.copyfile(REPO / "scripts/acg_cellgen/decks/check_single_top.rb", run_dir / "input/decks/check_single_top.rb")
    argv = ["/usr/bin/python3", "/work/input/pv_sky130.py",
            "--gds", "/work/input/cell.gds", "--netlist", "/work/input/cell.sp",
            "--topcell", cell["topcell"], "--run-dir", "/work/output/pv",
            "--drc-deck", "/pdk/libs.tech/klayout/drc/sky130A_mr.drc",
            "--feol-deck", "/work/input/decks/sky130A-feol.lydrc",
            "--lvs-deck", "/pdk/libs.tech/klayout/lvs/sky130.lvs",
            "--klayout", "/usr/bin/klayout", "--reference-scale", str(cell["reference_scale"]),
            "--substrate", "VSS", "--timeout-seconds", "300"]
    mounts = [(run_dir, "/work"), (PDK, "/pdk:ro")]
    if cell.get("lvs_deck"):
        mounts.append((cell["lvs_deck"], "/pdk/libs.tech/klayout/lvs/sky130.lvs:ro"))
    result = podman(run_dir, mounts, argv, 900)
    (run_dir / "run.log").write_text(result["output"])
    summary = run_dir / "output/pv/pv_summary.json"
    data = json.loads(summary.read_text()) if summary.is_file() else None
    return {"exitCode": result["exitCode"], "elapsedSeconds": None, "argv": argv,
            "log": ref(run_dir / "run.log"),
            "summary": ref(summary) if summary.is_file() else None,
            "data": data}


def run_pex_reset(work, gds):
    run_dir = work / "pex-reset"
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    template = json.loads(PEX_TEMPLATE.read_text())
    request = {**template, "gds": {"path": str(gds), "sha256": sha(gds)},
               "cell": "research_nand_dff_reset_v1",
               "ports": ["D", "CLK", "RN", "Q", "VDD", "VSS"], "substrateNet": "VSS"}
    request_path = run_dir / "request.json"
    request_path.write_text(json.dumps(request, indent=2) + "\n")
    process = subprocess.Popen([PEX_INTERPRETER, str(PEX_DRIVER), "--input", str(request_path),
                                "--output", str(run_dir / "output"), "--timeout", "600"],
                               cwd=run_dir, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, start_new_session=True)
    output, _ = process.communicate(timeout=900)
    (run_dir / "run.log").write_text(output or "")
    extracted = run_dir / "output/extracted.rc.spice"
    evidence = run_dir / "output/extraction-evidence.json"
    return {"exitCode": process.returncode, "log": ref(run_dir / "run.log"),
            "request": ref(request_path),
            "extracted": ref(extracted) if extracted.is_file() else None,
            "extractionEvidence": ref(evidence) if evidence.is_file() else None,
            "extraction": json.loads(evidence.read_text()) if evidence.is_file() else None}


def drc_deck(work, gds, topcell, label):
    run_dir = work / "drc" / label
    shutil.rmtree(run_dir, ignore_errors=True)
    run_dir.mkdir(parents=True)
    shutil.copyfile(gds, run_dir / "cell.gds")
    results = {}
    for deck_id, deck, extra in (
            ("mr", "/pdk/libs.tech/klayout/drc/sky130A_mr.drc",
             ["-rd", f"top_cell={topcell}", "-rd", "feol=true", "-rd", "beol=true", "-rd", "offgrid=true"]),
            ("feol", "/repo/scripts/acg_cellgen/decks/sky130A-feol.lydrc", [])):
        report = run_dir / (deck_id + ".lyrdb")
        argv = ["/usr/bin/klayout", "-b", "-r", deck, "-rd", "input=/work/cell.gds",
                "-rd", f"report=/work/{deck_id}.lyrdb"] + extra
        result = podman(run_dir, [(run_dir, "/work"), (PDK, "/pdk:ro"), (REPO, "/repo:ro")], argv, 600)
        (run_dir / (deck_id + ".log")).write_text(result["output"])
        markers = 0
        if report.is_file():
            markers = len(re.findall(r"<item>", report.read_text(errors="replace")))
        results[deck_id] = {"exitCode": result["exitCode"], "markers": markers,
                            "report": ref(report) if report.is_file() else None}
    return results


def make_row(work, gds, topcell, width_nm, row_cell, out):
    config = {"gds": str(gds), "topcell": topcell, "widthNm": width_nm,
              "rowCell": row_cell, "out": str(out)}
    script = work / ("row_" + row_cell + ".py")
    script.write_text(r'''
import pya, json
CFG = json.loads(r"""__CONFIG__""")
layout = pya.Layout(); layout.read(CFG['gds']); origin_cell = layout.top_cell()
row = layout.create_cell(CFG['rowCell'])
for index in (0, 1):
    row.insert(pya.CellInstArray(origin_cell.cell_index(), pya.Trans(index * CFG['widthNm'], 0)))
row.flatten(True)
layout.rename_cell(row.cell_index(), CFG['rowCell'])
layout.write(CFG['out'])
print(json.dumps({'row': CFG['rowCell'], 'bbox': [layout.top_cell().bbox().left, layout.top_cell().bbox().bottom,
                    layout.top_cell().bbox().right, layout.top_cell().bbox().top]}))
'''.replace("__CONFIG__", json.dumps(config)))
    return run_limited([KLAYOUT, "-b", "-r", str(script)], work, 120)


def prov_outline_test(work):
    """Prove layer 235/4 is created by the KLayout LEF/DEF reader from a routed DEF outline."""
    def_path = REPO / "work/scratch/dff/fallback-compact-bridge-v1/routed.def"
    lef_path = REPO / "work/scratch/dff/compact-cards/cut-visibility-v1/inv-with-cuts.lef"
    config = {"def": str(def_path),
              "lefs": ["/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/lef/sky130_fd_sc_hd.tlef",
                       str(lef_path),
                       "/home/duhaochen/website-trial-v1/work/scratch/dff/compact-cards/cut-visibility-v1/nand-with-cuts.lef"]}
    script = work / "outline_provenance.py"
    script.write_text(r'''
import pya, json
CFG = json.loads(r"""__CONFIG__""")
tech = pya.Technology(); tech.load('/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/sky130hd.lyt')
opts = tech.load_layout_options; conf = opts.lefdef_config
conf.lef_files = CFG['lefs']; conf.produce_blockages = False; opts.lefdef_config = conf
layout = pya.Layout(); layout.read(CFG['def'], opts)
layers = []
for ix in layout.layer_indexes():
    info = layout.get_info(ix); region = pya.Region(layout.top_cell().begin_shapes_rec(ix))
    if not region.is_empty():
        layers.append({'layer': info.layer, 'datatype': info.datatype,
                       'bbox': [region.bbox().left, region.bbox().bottom, region.bbox().right, region.bbox().top]})
print(json.dumps({'def': CFG['def'], 'cells': [c.name for c in layout.each_cell()], 'layers': layers}))
'''.replace("__CONFIG__", json.dumps(config)))
    result = run_limited([KLAYOUT, "-b", "-r", str(script)], work, 120)
    return {"exitCode": result["exitCode"], "output": result["output"]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="all")
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "normalized").mkdir(exist_ok=True)
    (WORK / "audit").mkdir(exist_ok=True)
    if (WORK / "report.json").is_file():
        report = json.loads((WORK / "report.json").read_text())
    else:
        report = {"cells": {}, "pv": {}, "pvBaseline": {}, "pex": None, "postlayout": None,
                  "mergeTest": {}, "outlineProvenance": None}
    for key in ("cells", "pv", "pvBaseline", "mergeTest"):
        report.setdefault(key, {})

    if args.stage in ("all", "normalize"):
        for cell in CELLS:
            boundary = json.loads(cell["boundary"].read_text())
            origin = boundary.get("sourceOriginDbu") or cell["expected_origin_nm"]
            out = WORK / "normalized" / (cell["key"] + ".gds")
            audit = WORK / "audit" / (cell["key"] + ".json")
            config = {"key": cell["key"], "gds": str(cell["gds"]), "out": str(out), "audit": str(audit),
                      "origin_nm": origin, "translation_nm": cell["translation_nm"],
                      "lef": str(cell["lef"]), "topcell": cell["topcell"],
                      "remove_layers": [[235, 4]]}
            script = WORK / ("normalize_" + cell["key"] + ".py")
            script.write_text(NORMALIZE_SCRIPT.replace("__CONFIG__", json.dumps(config)))
            result = run_limited([KLAYOUT, "-b", "-r", str(script)], WORK, 300)
            report["cells"][cell["key"]] = {
                "source": ref(cell["gds"]), "boundary": ref(cell["boundary"]),
                "normalized": ref(out) if out.is_file() else None,
                "audit": ref(audit) if audit.is_file() else None,
                "auditData": json.loads(audit.read_text()) if audit.is_file() else None,
                "exitCode": result["exitCode"], "log": ref(script),
                "stdout": result["output"][-2000:],
            }
        (WORK / "normalize-report.json").write_text(json.dumps(report, indent=2) + "\n")

    if args.stage in ("all", "pv"):
        for cell in CELLS:
            gds = WORK / "normalized" / (cell["key"] + ".gds")
            if not gds.is_file():
                raise SystemExit("normalized GDS missing: " + str(gds))
            report["pv"][cell["key"]] = run_pv(WORK, cell, gds, cell["netlist"])
            report["pvBaseline"] = report.get("pvBaseline", {})
            report["pvBaseline"][cell["key"]] = run_pv(WORK, cell, cell["gds"], cell["netlist"],
                                                       label=cell["key"] + "__source")

    if args.stage in ("all", "pex"):
        gds = WORK / "normalized/dff_reset_compact.gds"
        report["pex"] = run_pex_reset(WORK, gds)
        extracted = WORK / "pex-reset/output/extracted.rc.spice"
        if extracted.is_file():
            post_out = WORK / "postlayout-equivalence.json"
            result = run_limited(["/usr/bin/python3", str(REPO / "scripts/acg_cellgen/dff_fallback_postlayout.py"),
                                  "--extracted", str(extracted), "--models", str(MODELS),
                                  "--reference-trace", str(RESET_TRACE),
                                  "--topcell", "research_nand_dff_reset_v1",
                                  "--out", str(post_out), "--variant", "reset"], WORK, 900)
            (WORK / "postlayout.log").write_text(result["output"])
            report["postlayout"] = {"exitCode": result["exitCode"],
                                    "receipt": ref(post_out) if post_out.is_file() else None,
                                    "data": json.loads(post_out.read_text()) if post_out.is_file() else None}

    if args.stage in ("all", "merge"):
        width = CELLS[0]["expected_size_nm"][0]
        source_row = WORK / "rows/source_row.gds"
        norm_row = WORK / "rows/normalized_row.gds"
        (WORK / "rows").mkdir(exist_ok=True)
        results = {}
        for label, gds, row_cell, out in (
                ("source", CELLS[0]["gds"], "row_source_reset", source_row),
                ("normalized", WORK / "normalized/dff_reset_compact.gds", "row_norm_reset", norm_row)):
            made = make_row(WORK, gds, CELLS[0]["topcell"], width, row_cell, out)
            results[label] = {"row": ref(out) if out.is_file() else None,
                              "makeExit": made["exitCode"], "makeOutput": made["output"][-800:]}
            if out.is_file():
                results[label]["drc"] = drc_deck(WORK, out, row_cell, "row_" + label)
        report["mergeTest"] = results

    if args.stage in ("all", "outline"):
        report["outlineProvenance"] = prov_outline_test(WORK)

    (WORK / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"stage": args.stage,
                      "normalized": list(report["cells"]),
                      "pv": {k: (v.get("data") or {}).get("overall_status") for k, v in report["pv"].items()},
                      "mergeDrc": {k: v.get("drc") for k, v in report["mergeTest"].items()},
                      "report": str(WORK / "report.json")}, indent=2, default=str))
    if args.stage == "all" and not all((v.get("data") or {}).get("pass") for v in report["pv"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
