#!/usr/bin/env python3
"""Real composed physical assembly of the validated fallback 70T NAND2/INV DFF.

Reuses the ff-composed-architecture-v1 assembly infrastructure (real research
INV/NAND2 card GDS+LEF, 9T 2700 nm row, M1 PG rail bridges, DEF pin BTerms,
OpenROAD pin-access/global/detailed route, exact-union KLayout merge) but with
the *validated fallback* gate netlist instead of the old invalid architecture.

Stages (run serially, each retains its log):
  prepare : parse fallback hierarchical netlist, assign card origins, emit the
            geometry-netlist JSON and a placement DEF;
  route   : one-thread OpenROAD pin_access + global_route + detailed_route with
            hard wall-clock / address-space limits, writes routed DEF+ODB;
  merge   : KLayout exact-union merge of routed DEF + frozen parent cards into a
            flat candidate GDS, with an independent union/rail/port audit.

Resource safety: every child gets its own process group, a hard timeout, and the
host MemAvailable is checked before each stage; the OpenROAD child gets a 16 GiB
virtual-memory ulimit. No autocell process is started.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path("/home/duhaochen/website-trial-v1")
FALLBACK = REPO / "evidence/acg-m02-dff-official-reset-v1/fallback"
BASE = Path("/home/duhaochen/dtco-m2-inputs/ff-composed-architecture-v1")
SEAM = Path("/home/duhaochen/dtco-m2-inputs/hierarchical-latch-assembly-v1/seam-safe-row-plan-v1")
OPENROAD = "/home/duhaochen/OpenROAD-flow-scripts/tools/install/OpenROAD/bin/openroad"
KLAYOUT = "/usr/bin/klayout"
TLEF = "/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/lef/sky130_fd_sc_hd.tlef"
MAKE_TRACKS = "/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/make_tracks.tcl"
WIDE_INV_LEF = SEAM / "cut-visibility-v1/inv-with-cuts.lef"
WIDE_NAND_LEF = SEAM / "cut-visibility-v1/nand-with-cuts.lef"
WIDE_INV_GDS = SEAM / "preflight/inv/candidate.gds"
WIDE_NAND_GDS = SEAM / "preflight/nand/candidate.gds"
CELL = "research_nand_dff_reset_v1"
CONTROL = "RN"
VARIANT = "reset"
ROW_Y = 3400
GATE_PITCH_GAP = 1350
CARD_WIDTH = {"inv": 9390, "nand": 8400}
COMPACT = Path("/home/duhaochen/website-trial-v1/work/scratch/dff/compact-cards")
COMPACT_WIDTH = {"inv": 2850, "nand": 4860}
COMPACT_MASTER = {"inv": "sky130_inverter_w1_0", "nand": "sky130_fd_sc_hd__nand2_1_w3_0_disp1"}
INV_LEF = WIDE_INV_LEF
NAND_LEF = WIDE_NAND_LEF
INV_GDS = WIDE_INV_GDS
NAND_GDS = WIDE_NAND_GDS
CARDS = "wide"
MASTER = {"inv": "sky130_inverter_w5_0_disp3", "nand": "sky130_fd_sc_hd__nand2_1_w6_0_disp2"}
SITE = "acg_sky130_research_w30_h2700"
MEM_FLOOR_KIB = 40 * 1024 * 1024


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ref(path):
    return {"path": str(path), "sha256": sha(path)}


def mem_available_kib():
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    raise SystemExit("cannot read MemAvailable")


def guard_memory(stage):
    available = mem_available_kib()
    if available < MEM_FLOOR_KIB:
        raise SystemExit(f"MemAvailable {available} KiB < 40 GiB floor before {stage}; stopping")


def run_limited(argv, cwd, timeout, env=None, memory_ulimit_kib=16777216):
    """Start a dedicated process group, apply an address-space limit, hard timeout."""
    guard_memory("stage " + " ".join(argv[:1]))
    started = time.time()
    wrapper = ["bash", "-c", f"ulimit -v {memory_ulimit_kib}; exec \"$@\"", "run-limited"] + argv
    process = subprocess.Popen(wrapper, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, start_new_session=True, env={**os.environ, **(env or {})})
    timed_out = False
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        output, _ = process.communicate()
    return {"argv": argv, "exitCode": process.returncode, "timedOut": timed_out,
            "elapsedSeconds": round(time.time() - started, 3), "output": output or ""}


def parse_gates():
    text = (FALLBACK / "hierarchical" / (CELL + ".sp")).read_text()
    gates = []
    for line in text.splitlines():
        words = line.split()
        if not words or not words[0].upper().startswith("X"):
            continue
        name, pins, master = words[0][1:], words[1:-1], words[-1]
        if master == "sky130_inverter":
            kind = "inv"
            ports = dict(zip(["A", "Y", "VDD", "VSS"], pins))
        elif master == "sky130_fd_pr__nand2_1":
            kind = "nand"
            ports = dict(zip(["A", "B", "VSS", "VDD", "Y"], pins))
        else:
            raise SystemExit("unsupported fallback master: " + master)
        gates.append({"instance": name, "kind": kind, "ports": ports})
    if len(gates) != 21:
        raise SystemExit(f"expected 21 fallback gates, got {len(gates)}")
    return gates


def build_plan(gates, variant="default"):
    gap_extra = {}

    gap_base = 1800 if variant == "spread" else 450 if variant == "c450" else GATE_PITCH_GAP

    def gap_for(name):
        return gap_base + gap_extra.get(name, 0)

    # congestion variants: widen the row around the two residual OpenROAD DRT hotspots
    if variant == "gap":
        gap_extra = {"s_sbf": 600, "s_q": 600}
    elif variant == "gap2":
        gap_extra = {"s_sbf": 600, "s_rbf": 1200, "s_q": 600}
    elif variant == "gap3":
        gap_extra = {"s_sbf": 600, "s_rbt": 600, "s_rbf": 900, "s_q": 600}
    elif variant == "spread":
        gap_extra = {}
    x = 4600
    instances = []
    for gate in gates:
        if instances:
            x += gap_for(gate["instance"])
        width = CARD_WIDTH[gate["kind"]]
        instances.append({"instance": gate["instance"], "kind": gate["kind"],
                          "master": MASTER[gate["kind"]], "originNm": [x, ROW_Y],
                          "orientation": "R0", "widthNm": width, "heightNm": 2700,
                          "ports": gate["ports"]})
        x += width
    row_end = x
    nets = {}
    for gate in instances:
        for pin, net in gate["ports"].items():
            direction = "out" if pin == "Y" else "power" if pin in ("VDD", "VSS") else "in"
            nets.setdefault(net, []).append({"instance": gate["instance"], "pin": pin,
                                             "direction": direction})
    external = ["D", "CLK", CONTROL, "Q", "VDD", "VSS"]
    for port in ("D", "CLK", CONTROL, "Q", "VDD", "VSS"):
        if port not in nets:
            raise SystemExit("missing net " + port)
    for net, terms in nets.items():
        drivers = [t for t in terms if t["direction"] == "out"]
        if net in ("D", "CLK", CONTROL):
            if drivers or not any(t["direction"] == "in" for t in terms):
                raise SystemExit("bad input port net " + net)
        elif net == "Q":
            if len(drivers) != 1:
                raise SystemExit("bad output port net Q")
        elif net in ("VDD", "VSS"):
            continue
        elif len(drivers) != 1:
            raise SystemExit(f"net {net} has {len(drivers)} drivers")
    signal_nets = [n for n in nets if n not in ("VDD", "VSS")]
    plan = {
        "schemaVersion": "acg.ff-assembly-staged-plan.v1",
        "variant": "fallback-" + VARIANT, "cardsProfile": CARDS,
        "source": str(FALLBACK / "hierarchical" / (CELL + ".sp")),
        "sourceSha256": sha(FALLBACK / "hierarchical" / (CELL + ".sp")),
        "cellCount": len(instances), "nmosPmosTotal": 70,
        "instanceOriginsSite30Aligned": all(i["originNm"][0] % 30 == 10 for i in instances),
        "parentBoundsNm": [4600, ROW_Y, row_end, 6100],
        "rowWidthNm": row_end - 4600, "gapNm": GATE_PITCH_GAP,
        "externalPorts": external, "instances": instances, "nets": dict(sorted(nets.items())),
        "signalNetCount": len(signal_nets), "totalNetCount": len(nets),
        "state": "offline prepared; routing and verification pending",
    }
    return plan, row_end


def def_text(plan, row_end):
    qx = 230 + 460 * ((row_end + 1000 - 230 + 459) // 460)
    queries = {"D": 2070, "CLK": 2530, CONTROL: 3450, "Q": qx}
    for name, x in queries.items():
        if (x - 230) % 460:
            raise SystemExit(f"pin {name} x not on 460 nm grid")
    die_x = row_end + 6000
    instances = plan["instances"]
    lines = ["VERSION 5.8 ;", 'DIVIDERCHAR "/" ;', 'BUSBITCHARS "[]" ;',
             f"DESIGN {CELL} ;", "UNITS DISTANCE MICRONS 1000 ;",
             f"DIEAREA ( 0 0 ) ( {die_x} 20000 ) ;",
             f"ROW row0 {SITE} 4600 {ROW_Y} N DO {(row_end - 4600) // 30} BY 1 STEP 30 0 ;",
             f"COMPONENTS {len(instances)} ;"]
    for item in instances:
        lines.append(f"- {item['instance']} {item['master']} + PLACED ( {item['originNm'][0]} {ROW_Y} ) N ;")
    lines += ["END COMPONENTS", "PINS 4 ;"]
    for name in ("D", "CLK", CONTROL, "Q"):
        direction = "OUTPUT" if name == "Q" else "INPUT"
        lines.append(f"- {name} + NET {name} + DIRECTION {direction} + USE SIGNAL + LAYER met2 "
                     f"( -130 -160 ) ( 130 160 ) + FIXED ( {queries[name]} 4830 ) N ;")
    lines += ["END PINS", "SPECIALNETS 2 ;"]
    for net, y, use in (("VDD", 6100, "POWER"), ("VSS", ROW_Y, "GROUND")):
        terms = " ".join(f"( {i['instance']} {net} )" for i in instances)
        lines.append(f"- {net} {terms} + USE {use}")
        for k, (a, b) in enumerate(zip(instances, instances[1:])):
            x1 = a["originNm"][0] + a["widthNm"]
            x2 = b["originNm"][0]
            prefix = "+ ROUTED" if k == 0 else "NEW"
            suffix = " ;" if k == len(instances) - 2 else ""
            lines.append(f"  {prefix} met1 140 ( {x1} {y} ) ( {x2} * ){suffix}")
    signal = [n for n in plan["nets"] if n not in ("VDD", "VSS")]
    lines += ["END SPECIALNETS", f"NETS {len(signal)} ;"]
    for net in signal:
        terms = " ".join(f"( {t['instance']} {t['pin']} )" for t in plan["nets"][net])
        if net in ("D", "CLK", CONTROL, "Q"):
            terms += f" ( PIN {net} )"
        lines.append(f"- {net} {terms} ;")
    lines += ["END NETS", "END DESIGN"]
    return "\n".join(lines) + "\n", queries, die_x


def route_tcl(work, routed_def, routed_odb, guide, congestion, drc_prefix, die_x):
    read = "\n".join([f"read_lef {TLEF}", f"read_lef {INV_LEF}", f"read_lef {NAND_LEF}",
                      f"read_def {work / 'input' / 'cell.def'}", f"source {MAKE_TRACKS}",
                      "set_thread_count 1", "set_routing_layers -signal met1-met5"])
    xmax = die_x / 1000.0
    obstructions = []
    for layer in ("met2", "met4"):
        obstructions += [f"create_obstruction -layer {layer} -region {{0 0 {xmax} 3.4}}",
                         f"create_obstruction -layer {layer} -region {{0 6.1 {xmax} 20}}"]
    obstructions += [f"create_obstruction -layer met1 -region {{0 0 {xmax} 3.20}}",
                     f"create_obstruction -layer met1 -region {{0 6.30 {xmax} 20}}",
                     f"create_obstruction -layer met3 -region {{0 0 {xmax} 3.15}}",
                     f"create_obstruction -layer met3 -region {{0 6.35 {xmax} 20}}",
                     f"create_obstruction -layer met5 -region {{0 0 {xmax} 1.79}}",
                     f"create_obstruction -layer met5 -region {{0 7.61 {xmax} 20}}"]
    body = "\n".join([
        read, *obstructions, "pin_access -min_access_points 1",
        f"global_route -allow_congestion -guide_file {guide} -congestion_report_file {congestion} -verbose",
        f"set route_error [catch {{detailed_route -no_pin_access -droute_end_iter 120 -drc_report_iter_step 1 -output_drc {drc_prefix}}} route_message]",
        'puts "DETAILED_ROUTE_STATUS $route_error $route_message"',
        f"write_def {routed_def}", f"write_db {routed_odb}",
        "if {$route_error != 0} { exit 1 }", "exit"])
    return body


MERGE_TEMPLATE = r'''
import pya,json,hashlib,re
CFG = json.loads(r"""__CONFIG__""")
plan_path = CFG['plan']; routed_path = CFG['routed']
inv_gds = CFG['inv_gds']; nand_gds = CFG['nand_gds']
inv_lef = CFG['inv_lef']; nand_lef = CFG['nand_lef']; tlef = CFG['tlef']
topcell = CFG['topcell']; target_path = CFG['target']; report_path = CFG['report']
plan = json.load(open(plan_path))
instances = plan['instances']; nets = plan['nets']
parents = {'inv': inv_gds, 'nand': nand_gds}
lefs = [tlef, inv_lef, nand_lef]
tech = pya.Technology(); tech.load('/home/duhaochen/OpenROAD-flow-scripts/flow/platforms/sky130hd/sky130hd.lyt')
opts = tech.load_layout_options; conf = opts.lefdef_config; conf.lef_files = lefs; conf.produce_blockages = False; opts.lefdef_config = conf
layout = pya.Layout(); layout.read(routed_path, opts); top = layout.cell(topcell)
assert top and layout.dbu == .001
physical = {}
for kind, path in parents.items():
    src = pya.Layout(); src.read(str(path)); physical[kind] = src.top_cell().name
all_inst = list(top.each_inst())
master_names = set(physical.values())
inst = [i for i in all_inst if i.cell.name in master_names]
assert len(inst) == len(instances), (len(inst), len(instances))
observed = sorted((i.cell.name, i.trans.disp.x, i.trans.disp.y) for i in inst)
expected_ins = sorted((physical[i['kind']], *i['originNm']) for i in instances)
assert observed == expected_ins
for c in layout.each_cell():
    if c.cell_index() != top.cell_index() and not c.name.startswith('VIA_') and not c.name.endswith('_DEF_FILL'):
        c.clear()
base = layout.dup(); bt = base.cell(topcell); bt.flatten(True)
expected = {}
for ix in base.layer_indexes():
    info = base.get_info(ix); reg = pya.Region(bt.begin_shapes_rec(ix))
    if not reg.is_empty(): expected[(info.layer, info.datatype)] = reg
for kind, path in parents.items():
    src = pya.Layout(); src.read(str(path)); master = src.top_cell()
    dst = layout.cell(master.name); assert dst; dst.copy_tree(master)
for item in instances:
    src = pya.Layout(); src.read(str(parents[item['kind']])); master = src.top_cell()
    assert master.name == physical[item['kind']] and item['orientation'] == 'R0'
    for ix in src.layer_indexes():
        info = src.get_info(ix); reg = pya.Region(master.begin_shapes_rec(ix))
        if not reg.is_empty():
            key = (info.layer, info.datatype)
            reg = reg.transformed(pya.ICplxTrans(src.dbu / layout.dbu, 0, False, *item['originNm']))
            expected[key] = expected.get(key, pya.Region()) + reg
if CFG.get('nwell_bridge'):
    # Assembly-level n-well bridge: all cards share one VDD n-well; joining the well
    # islands across the narrow card gaps removes the per-island nwell.2a spacing
    # violation without touching any device, diffusion or routing geometry.
    for a, b in zip(instances, instances[1:]):
        x0 = a['originNm'][0] + a['widthNm'] - 200
        x1 = b['originNm'][0] + 200
        box = pya.Box(x0, 4580, x1, 6530)
        top.shapes(layout.layer(64, 20)).insert(box)
        expected[(64, 20)] = expected.get((64, 20), pya.Region()) + pya.Region(box)
for c in layout.each_cell():
    if c.cell_index() == top.cell_index() or c.name.startswith('VIA_'):
        continue
    for ix in layout.layer_indexes():
        for sh in list(c.shapes(ix).each()):
            if sh.is_text(): sh.delete()
for ix in layout.layer_indexes():
    for sh in list(top.shapes(ix).each()):
        if sh.is_text(): sh.delete()
text = open(routed_path).read(); section = text.split('PINS 4 ;', 1)[1].split('END PINS', 1)[0]
pat = r'-\s+(\w+)\s+\+ NET\s+(\w+).*?\+ LAYER\s+(\w+)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\).*?\+ FIXED\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\w+)\s*;'
ports = {}
for m in re.finditer(pat, section, re.S):
    name, net, layer, x1, y1, x2, y2, x, y, orientation = m.groups()
    assert name == net and layer == 'met2' and orientation == 'N'
    x1, y1, x2, y2, x, y = map(int, (x1, y1, x2, y2, x, y))
    assert (x1, y1, x2, y2) == (-130, -160, 130, 160)
    box = pya.Box(x + x1, y + y1, x + x2, y + y2)
    assert box.bottom >= 3400 and box.top <= 6100
    ports[name] = [x, y]
    top.shapes(layout.layer(69, 20)).insert(box); expected[(69, 20)] = expected.get((69, 20), pya.Region()) + pya.Region(box)
    top.shapes(layout.layer(69, 5)).insert(pya.Text(name, pya.Trans(x, y)))
assert set(ports) == {'CLK', 'D', CFG['control'], 'Q'}
for name, y in [('VDD', 6100), ('VSS', 3400)]:
    top.shapes(layout.layer(68, 5)).insert(pya.Text(name, pya.Trans(8000, y)))
top.flatten(True); layout.write(str(target_path))
out = pya.Layout(); out.read(str(target_path)); assert out.dbu == .001; t = out.top_cell()
actual = {}
for ix in out.layer_indexes():
    info = out.get_info(ix); reg = pya.Region(t.begin_shapes_rec(ix))
    if not reg.is_empty(): actual[(info.layer, info.datatype)] = reg
mismatches = []
for key in sorted(set(expected) | set(actual)):
    a = actual.get(key, pya.Region()); e = expected.get(key, pya.Region())
    extra = (a - e).area(); missing = (e - a).area()
    if extra or missing: mismatches.append({'layer': key, 'extraNm2': extra, 'missingNm2': missing})
m1 = actual[(68, 20)].merged(); rails = {}
for name, y in [('VDD', 6100), ('VSS', 3400)]:
    matches = []
    for poly in m1.each():
        region = pya.Region(poly)
        if all(not (region & pya.Region(pya.Box(i['originNm'][0] + i['widthNm'] // 2, y - 1,
                                                i['originNm'][0] + i['widthNm'] // 2 + 1, y + 1))).is_empty()
               for i in instances):
            matches.append(region)
    assert len(matches) == 1, name
    rails[name] = matches[0]
assert (rails['VDD'] & rails['VSS']).is_empty()
for name, (x, y) in ports.items():
    assert not (actual[(69, 20)] & pya.Region(pya.Box(x, y, x + 1, y + 1))).is_empty()
h = lambda p: hashlib.sha256(open(p, 'rb').read()).hexdigest()
result = {'schema': 'acg.fallback-dff.exact-union.v1', 'pass': not mismatches,
          'mismatches': mismatches, 'layersCompared': len(set(expected) | set(actual)),
          'instances': len(instances), 'signalNets': plan['signalNetCount'],
          'totalNets': plan['totalNetCount'], 'mosCount': 70, 'ports': ports,
          'vddVssPhysicalM1ContinuousAcrossParents': True,
          'candidateSha256': h(target_path), 'routedDefSha256': h(routed_path),
          'planSha256': h(plan_path), 'parentSha256': {k: h(str(v)) for k, v in parents.items()},
          'scope': 'Exact non-text geometry union, real DEF BTerm rectangles and continuous supply rails; '
                   'independent DRC/LVS/PEX follow in the downstream harness.'}
open(report_path, 'w').write(json.dumps(result, indent=2) + '\n')
print(json.dumps(result)); assert not mismatches
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "route", "merge", "release", "all"])
    parser.add_argument("--work", default=None)
    parser.add_argument("--variant", choices=["default", "gap", "gap2", "gap3", "spread", "c450"], default="default")
    parser.add_argument("--dff-variant", choices=["reset", "set"], default="reset")
    parser.add_argument("--cards", choices=["wide", "compact"], default="wide")
    parser.add_argument("--nwell-bridge", action="store_true")
    parser.add_argument("--or-seed", type=int, default=0)
    args = parser.parse_args()
    global CELL, CONTROL, VARIANT, FALLBACK, CARD_WIDTH, MASTER, INV_LEF, NAND_LEF, INV_GDS, NAND_GDS, CARDS
    if args.cards == "compact":
        CARD_WIDTH = dict(COMPACT_WIDTH)
        MASTER = dict(COMPACT_MASTER)
        INV_LEF = COMPACT / "cut-visibility-v1/inv-with-cuts.lef"
        NAND_LEF = COMPACT / "cut-visibility-v1/nand-with-cuts.lef"
        INV_GDS = COMPACT / "preflight/inv/candidate.gds"
        NAND_GDS = COMPACT / "preflight/nand/candidate.gds"
        CARDS = "compact"
    if args.dff_variant == "set":
        CELL = "research_nand_dff_set_v1"
        CONTROL = "SN"
        FALLBACK = REPO / "work/scratch/dff/fallback-set-v1"
    VARIANT = args.dff_variant
    work = Path(args.work).resolve() if args.work else REPO / ("work/scratch/dff/fallback-set-physical-v1" if VARIANT == "set" else "work/scratch/dff/fallback-physical-v1")
    if args.stage in ("prepare", "all"):
        work.mkdir(parents=True, exist_ok=True)
        (work / "input").mkdir(exist_ok=True)
        gates = parse_gates()
        plan, row_end = build_plan(gates, args.variant)
        (work / "input" / "geometry-netlist.json").write_text(json.dumps(plan, indent=2) + "\n")
        text, queries, die_x = def_text(plan, row_end)
        (work / "input" / "cell.def").write_text(text)
        (work / "input" / "prepare.json").write_text(json.dumps({
            "cell": CELL, "gates": len(gates), "rowEndNm": row_end, "dieXNm": die_x,
            "pins": queries,
            "files": {name: ref(work / "input" / name)
                      for name in ("geometry-netlist.json", "cell.def")},
        }, indent=2) + "\n")
        print(json.dumps({"stage": "prepare", "gates": len(gates), "rowEndNm": row_end,
                          "pins": queries}, indent=2))
    if args.stage in ("route", "all"):
        plan = json.loads((work / "input" / "geometry-netlist.json").read_text())
        routed_def = work / "routed.def"
        routed_odb = work / "routed.odb"
        tcl = work / "route.tcl"
        tcl.write_text(route_tcl(work, routed_def, routed_odb, work / "route.guide",
                                 work / "congestion.rpt", work / "route-drc", 220000))
        if args.or_seed:
            tcl.write_text(tcl.read_text().replace("detailed_route ", f"detailed_route -or_seed {args.or_seed} "))
        result = run_limited([OPENROAD, "-no_init", "-exit", str(tcl)], work, 330)
        (work / "route.log").write_text(result["output"])
        memory = max([float(x) for x in re.findall(r"peak = ([0-9.]+)", result["output"])] or [0.0])
        status = {"stage": "route", "exitCode": result["exitCode"], "timedOut": result["timedOut"],
                  "elapsedSeconds": result["elapsedSeconds"],
                  "routedDef": ref(routed_def) if routed_def.is_file() else None,
                  "routedOdb": ref(routed_odb) if routed_odb.is_file() else None,
                  "log": ref(work / "route.log"),
                  "finalDrcReport": ref(work / "route-drc.rpt") if (work / "route-drc.rpt").is_file() else None,
                  "nativeRouterFinalDrcCount": ((work / "route-drc.rpt").stat().st_size
                                                if (work / "route-drc.rpt").is_file() else None),
                  "peakMemoryMbObserved": memory}
        (work / "route.status.json").write_text(json.dumps(status, indent=2) + "\n")
        print(json.dumps(status, indent=2))
        if result["exitCode"] != 0 or result["timedOut"]:
            raise SystemExit(1)
    if args.stage in ("merge", "all"):
        plan_path = work / "input" / "geometry-netlist.json"
        merge_script = work / "merge.py"
        target = work / "candidate.gds"
        report = work / "merge-audit.json"
        config = {"plan": str(plan_path), "routed": str(work / "routed.def"),
                  "inv_gds": str(INV_GDS), "nand_gds": str(NAND_GDS),
                  "inv_lef": str(INV_LEF), "nand_lef": str(NAND_LEF), "tlef": TLEF,
                  "topcell": CELL, "target": str(target), "report": str(report), "control": CONTROL,
                  "nwell_bridge": bool(args.nwell_bridge)}
        merge_script.write_text(MERGE_TEMPLATE.replace("__CONFIG__", json.dumps(config)))
        for path in (target, report):
            if path.exists():
                path.unlink()
        result = run_limited([KLAYOUT, "-b", "-r", str(merge_script)], work, 120,
                             memory_ulimit_kib=8388608)
        (work / "merge.log").write_text(result["output"])
        status = {"stage": "merge", "exitCode": result["exitCode"], "timedOut": result["timedOut"],
                  "elapsedSeconds": result["elapsedSeconds"],
                  "candidateGds": ref(target) if target.is_file() else None,
                  "audit": ref(report) if report.is_file() else None,
                  "log": ref(work / "merge.log")}
        (work / "merge.status.json").write_text(json.dumps(status, indent=2) + "\n")
        print(json.dumps(status, indent=2))
        if result["exitCode"] != 0:
            print(result["output"][-4000:])
            raise SystemExit(1)


    if args.stage in ("release", "all"):
        import subprocess as sp
        candidate = work / "candidate.gds"
        if not candidate.is_file():
            raise SystemExit("merged candidate GDS missing")
        plan = json.loads((work / "input" / "geometry-netlist.json").read_text())
        manifest = {
            "technology": "sky130", "schema_version": 1, "mode": "routed", "topcell": CELL,
            "terminals": [{"expected_net": net} for net in ("D", "CLK", CONTROL, "Q", "VDD", "VSS")],
            "sourceGdsSha256": sha(candidate),
        }
        (work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        profile = {
            "schemaVersion": "acg.lef.diagnostic-profile.v1", "subckt": CELL,
            "pins": {"D": "INPUT", "CLK": "INPUT", CONTROL: "INPUT", "Q": "OUTPUT",
                     "VDD": "POWER", "VSS": "GROUND"},
            "siteWidthNm": 30, "siteHeightNm": 2700, "rowCount": 1,
            "scope": "provisional research SITE; composed fallback DFF row; no abutment qualification",
        }
        (work / "lef-profile.json").write_text(json.dumps(profile, indent=2) + "\n")
        # composite boundary from the actual flattened candidate extents, snapped to the 30 nm grid
        bbox_script = work / "bbox.py"
        bbox_json = work / "bbox.json"
        bbox_script.write_text(
            "import pya,json\n"
            f"layout=pya.Layout();layout.read(r'{candidate}')\n"
            "b=layout.top_cell().bbox();\n"
            f"open(r'{bbox_json}','w').write(json.dumps({{'left':b.left*0.001,'bottom':b.bottom*0.001,'right':b.right*0.001,'top':b.top*0.001,'dbu':layout.dbu}}))\n")
        bbox_run = run_limited([KLAYOUT, "-b", "-r", str(bbox_script)], work, 60,
                               memory_ulimit_kib=4194304)
        if bbox_run["exitCode"] != 0 or not bbox_json.is_file():
            raise SystemExit("candidate bbox extraction failed: " + bbox_run["output"][-2000:])
        bbox = json.loads(bbox_json.read_text()) if bbox_json.is_file() else {}
        # Boundary frame mirrors the retained composed-assembly convention: X origin/width are
        # the declared site-grid row extents with the same 2710/1970 nm margins, Y equals the
        # retained parent card boxes 3400..6100 nm. The writer validates mapped geometry itself.
        parent = plan["parentBoundsNm"]
        x0 = parent[0] - 2710
        x1 = parent[2] + 1970
        if x0 % 30 or (x1 - x0) % 30:
            raise SystemExit("plan-derived composite boundary is not on the 30 nm site grid")
        boundary = {
            "schemaVersion": "acg.lef.composite-boundary.v1", "sourceGdsSha256": sha(candidate),
            "topcell": CELL, "dbuUm": "0.001", "sourceOriginDbu": [x0, 3400],
            "sizeDbu": [x1 - x0, 2700],
            "provenance": "Diagnostic external row boundary from the merged fallback DFF row extents, "
                          "same margin convention as the retained composed DFF evidence; Y equals the "
                          "retained parent card row 3400..6100 nm. No row placement, abutment or Liberty qualification.",
        }
        (work / "composite-boundary.json").write_text(json.dumps(boundary, indent=2) + "\n")
        flat = FALLBACK / "flat" / (CELL + ".sp")
        layer_map = BASE / "physical-abstract-preparation-v2/layer-map.json"
        physical = work / "physical"
        shutil.rmtree(physical, ignore_errors=True)
        argv = [sys.executable, str(REPO / "scripts/acg_cellgen/dff_official_physical.py"),
                "--gds", str(candidate), "--manifest", str(work / "manifest.json"),
                "--netlist", str(flat), "--topcell", CELL,
                "--ports", "D", "CLK", CONTROL, "Q", "VDD", "VSS",
                "--lef-profile", str(work / "lef-profile.json"),
                "--output-dir", str(physical),
                "--layer-map", str(layer_map),
                "--composite-boundary", str(work / "composite-boundary.json")]
        release = sp.run(argv, cwd=work, text=True, stdout=sp.PIPE, stderr=sp.STDOUT, timeout=1800)
        (work / "release.log").write_text(release.stdout)
        status = {"stage": "release", "exitCode": release.returncode,
                  "manifest": ref(work / "manifest.json"),
                  "lefProfile": ref(work / "lef-profile.json"),
                  "compositeBoundary": ref(work / "composite-boundary.json"),
                  "bboxNm": bbox, "log": ref(work / "release.log"),
                  "physicalReceipt": ref(physical / "receipt.json") if (physical / "receipt.json").is_file() else None}
        (work / "release.status.json").write_text(json.dumps(status, indent=2) + "\n")
        print(json.dumps(status, indent=2))
        if release.returncode != 0:
            print(release.stdout[-4000:])
            raise SystemExit(1)


if __name__ == "__main__":
    main()
