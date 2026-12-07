#!/usr/bin/env python3
"""Measured NLDM via LibCharX. JSON input contains frozen files, explicit pins and truth tables.
CLI: --input JSON --output DIR --libcharx-root DIR --ngspice FILE [--timeout SECONDS].
Power is a transient estimate; area is the matching LEF macro SIZE in square micrometres.
"""
from __future__ import annotations
import argparse
import bisect
import ast
from contextlib import redirect_stdout
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys

_active_worker = None
def _terminate_worker(signum, _frame):
    if _active_worker is not None and _active_worker.poll() is None:
        try: os.killpg(_active_worker.pid, signal.SIGKILL)
        except ProcessLookupError: pass
    raise SystemExit(128 + signum)

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
def need(ok, message):
    if not ok: raise ValueError(message)
def valid_name(s):
    return isinstance(s, str) and bool(IDENT.fullmatch(s))
def positive(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x) and x > 0
def filehash(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def frozen(item):
    need(isinstance(item, dict) and set(item) == {"path", "sha256"}, "invalid frozen file")
    p = Path(item["path"])
    need(p.is_absolute() and p.is_file() and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) and filehash(p) == item["sha256"], "missing or changed frozen file")
    need(not any(c in str(p) for c in '\n\r"'), "invalid path")
    return p.resolve()
def number_array(value, name):
    need(isinstance(value, list) and value and len(value) <= 5 and all(positive(v) for v in value) and all(x < y for x, y in zip(value, value[1:])), "invalid " + name)
    return value
def truth_expression(function, inputs, bits):
    tree = ast.parse(function.replace("!", "~"), mode="eval")
    values = dict(zip(inputs, bits))
    def evaluate(node):
        if isinstance(node, ast.Name) and node.id in values: return values[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Invert): return 1 - evaluate(node.operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitAnd, ast.BitOr, ast.BitXor)):
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.BitAnd): return left & right
            if isinstance(node.op, ast.BitOr): return left | right
            return left ^ right
        raise ValueError("unsupported truth expression")
    return evaluate(tree.body)
def arcs_for(cell):
    inputs = cell["inputs"]
    table = cell["truthTable"]
    need(isinstance(table, dict) and set(table) == {''.join(str(x) for x in bits) for bits in itertools.product((0, 1), repeat=len(inputs))} and all(type(v) is int and v in (0, 1) for v in table.values()), "incomplete truth table")
    for bits in itertools.product((0, 1), repeat=len(inputs)):
        need(truth_expression(cell["function"], inputs, bits) == table["".join(map(str, bits))], "function and truth table differ")
    arcs = []
    for i, pin in enumerate(inputs):
        others = [p for p in inputs if p != pin]
        for bits in itertools.product((0, 1), repeat=len(others)):
            fixed = dict(zip(others, bits))
            vector = [fixed.get(p, 0) for p in inputs]
            lo = table[''.join(map(str, vector))]
            vector[i] = 1
            hi = table[''.join(map(str, vector))]
            if lo != hi:
                arcs.append({"input": pin, "fixed": fixed, "sense": "positive_unate" if hi > lo else "negative_unate"})
    need({a["input"] for a in arcs} == set(inputs), "all inputs require sensitized arcs")
    return arcs
def arc_batches(arcs):
    """Cover conditional arcs with native batches measuring one arc per input."""
    by_input = {}
    for arc in arcs:
        by_input.setdefault(arc["input"], []).append(arc)
    candidates = list(itertools.product(*by_input.values()))
    remaining = set(range(len(arcs)))
    result = {}
    while remaining:
        batch = max(candidates, key=lambda group: sum(arcs.index(arc) in remaining for arc in group))
        covered = [arcs.index(arc) for arc in batch if arcs.index(arc) in remaining]
        need(bool(covered), "conditional arc batching failed")
        selected = {arc["input"]: arc["fixed"] for arc in batch}
        for index in covered:
            result[index] = selected
            remaining.remove(index)
    return result

def pin_mapping(cell, ports):
    """All source ports are declared exactly once; body ties name an explicit rail.

    Body ties remain in the frozen cell config and manifest. The native LibCharX
    rail directions below are only an adapter for those validated voltage ties.
    """
    names = [cell["output"], cell["power"], cell["ground"], *cell["inputs"]]
    bodies = cell.get("bodyPins", {})
    need(valid_name(cell["name"]) and isinstance(bodies, dict), "invalid pin mapping")
    need(all(valid_name(x) for x in names) and len(set(names)) == len(names)
         and 1 <= len(cell["inputs"]) <= 3, "invalid pin mapping")
    need(all(valid_name(pin) and pin not in names and rail in (cell["power"], cell["ground"])
             for pin, rail in bodies.items()), "invalid explicit body pin mapping")
    need(all(pin not in bodies or bodies[pin] == rail for pin, rail in
             (("VPB", cell["power"]), ("VNB", cell["ground"]))), "SKY130 body pin tied to wrong rail")
    declared = names + list(bodies)
    need(len(ports) == len(set(ports)) and len(ports) == len(declared)
         and set(ports) == set(declared), "netlist ports differ from explicit pin/body map")
    return bodies

def bind_body_nodes(cell, nodes):
    for body, rail in cell.get("bodyPins", {}).items():
        nodes[body] = nodes[rail]

def lef_area(text, name):
    macro = re.search(r"\bMACRO\s+" + re.escape(name) + r"\s+(.*?)\bEND\s+" + re.escape(name) + r"(?:\s|$)", text, re.S)
    need(macro is not None, "cell absent from LEF")
    size = re.search(r"\bSIZE\s+([0-9.eE+-]+)\s+BY\s+([0-9.eE+-]+)\s*;", macro[1])
    need(size is not None, "LEF SIZE absent")
    area = float(size[1]) * float(size[2])
    need(positive(area), "invalid LEF area")
    return area
def fmt(v):
    need(math.isfinite(v), "nonfinite Liberty value")
    return format(v, ".12g")
def table_lines(name, t, power=False):
    lines = [f"      {name} ({'scan_power' if power else 'scan_nldm'}) {{"]
    lines += ['        index_1 ("' + ', '.join(fmt(v * 1e9) for v in t["index_1"]) + '");',
              '        index_2 ("' + ', '.join(fmt(v * 1e12) for v in t["index_2"]) + '");']
    lines += ['        values ( ' + ', '.join('"' + ', '.join(fmt(v * (1e12 if power else 1e9)) for v in row) + '"' for row in t["values"]) + ' );', '      }']
    return lines
def emit(config, cells):
    # ABC reads template axes before per-table overrides; use the measured grid.
    measured = cells[0][2][0][1]["cell_rise"]
    axes = ['    index_1 ("' + ', '.join(fmt(v * 1e9) for v in measured["index_1"]) + '");',
            '    index_2 ("' + ', '.join(fmt(v * 1e12) for v in measured["index_2"]) + '");']
    lines = ['library (dtco_scan) {', '  technology : cmos;', '  delay_model : table_lookup;',
             '  time_unit : "1ns";', '  voltage_unit : "1V";', '  current_unit : "1mA";',
             '  capacitive_load_unit (1, pf);', '  leakage_power_unit : "1nW";', f'  nom_voltage : {fmt(config["supplyVolts"])};',
             f'  nom_temperature : {fmt(config["temperatureC"])};',
             '  input_threshold_pct_rise : 50;', '  input_threshold_pct_fall : 50;',
             '  output_threshold_pct_rise : 50;', '  output_threshold_pct_fall : 50;',
             '  slew_lower_threshold_pct_rise : 20;', '  slew_lower_threshold_pct_fall : 20;',
             '  slew_upper_threshold_pct_rise : 80;', '  slew_upper_threshold_pct_fall : 80;',
             '  lu_table_template (scan_nldm) {', '    variable_1 : input_net_transition;',
             '    variable_2 : total_output_net_capacitance;', *axes, '  }', '  power_lut_template (scan_power) {', '    variable_1 : input_transition_time;', '    variable_2 : total_output_net_capacitance;', *axes, '  }']
    for cell, area, timing, capacitances, powers, leakage in cells:
        lines += [f'  cell ({cell["name"]}) {{', f'    area : {fmt(area)};']
        for bits, power in leakage.items():
            condition = ' & '.join(pin if bit == '1' else '!' + pin for pin, bit in zip(cell["inputs"], bits))
            lines += ['    leakage_power () {', f'      when : "{condition}";', f'      value : {fmt(power * 1e9)};', '    }']
        for pin in cell["inputs"]:
            cap = capacitances[pin]
            lines += [f'    pin ({pin}) {{', '      direction : input;',
                      f'      rise_capacitance : {fmt(cap["rise_capacitance"] * 1e12)};',
                      f'      fall_capacitance : {fmt(cap["fall_capacitance"] * 1e12)};', '    }']
        lines += [f'    pin ({cell["output"]}) {{', '      direction : output;', f'      function : "{cell["function"]}";']
        for arc, measured in timing:
            lines += ['      timing () {', f'        related_pin : "{arc["input"]}";', f'        timing_sense : {arc["sense"]};']
            if arc["fixed"]:
                condition = ' & '.join(pin if val else '!' + pin for pin, val in arc["fixed"].items())
                lines += [f'        when : "{condition}";']
            for key in ("cell_rise", "cell_fall", "rise_transition", "fall_transition"):
                lines.extend(table_lines(key, measured[key]))
            lines.append('      }')
            key = (arc["input"], tuple(arc["fixed"].values()))
            lines += ['      internal_power () {', f'        related_pin : "{arc["input"]}";']
            if arc["fixed"]:
                condition = ' & '.join(pin if val else '!' + pin for pin, val in arc["fixed"].items())
                lines += [f'        when : "{condition}";']
            for name in ("rise_power", "fall_power"):
                lines.extend(table_lines(name, powers[key][name], power=True))
            lines.append('      }')
        lines += ['    }', '  }']
    lines += ['}']
    return '\n'.join(lines) + '\n'
def power_pretransition(config):
    """Opt-in initialization time; omission preserves the original scan policy."""
    window = config["powerWindowSeconds"]
    legacy = min(window / 2, max(100 * max(config["slewSeconds"]), 1e-9))
    value = config.get("powerPretransitionSeconds", legacy)
    need(positive(value) and legacy <= value <= window / 2,
         "invalid power pretransition duration")
    return value


def power_measurement_windows(config):
    start = power_pretransition(config)
    window = config["powerWindowSeconds"]
    stop = start + max(config["slewSeconds"]) / 0.6 + window
    end = stop - window * 0.1
    return {"pretransitionSeconds": start, "transientStopSeconds": stop,
            "energyIntegrationSeconds": [start, end],
            "staticSampleSeconds": [end-window*f for f in (0.2, 0.1, 0)],
            "pretransitionSampleSeconds": [start-config["powerTimeStepSeconds"]-start*f for f in (0.2, 0.1, 0)],
            "baselineSwitchSecondsBySlew": [start+slew/1.2 for slew in config["slewSeconds"]]}


def ngspice_environment(config):
    """An optional hash-pinned private spinit; the default environment is unchanged."""
    env = {**os.environ, "OMP_NUM_THREADS": "1"}
    if "ngspiceStartup" in config:
        startup = frozen(config["ngspiceStartup"])
        threads = config.get("ngspiceThreads")
        need(startup.name == "spinit" and isinstance(threads, int) and not isinstance(threads, bool)
             and 1 <= threads <= 64, "invalid pinned ngspice startup policy")
        need(not (Path.home() / ".spiceinit").exists() and not (Path.cwd() / ".spiceinit").exists(),
             "user/local spiceinit would override pinned startup")
        env["SPICE_SCRIPTS"] = str(startup.parent)
    else:
        need("ngspiceThreads" not in config, "thread count requires pinned startup")
    return env


def verify_ngspice_startup(config, ng, work):
    if "ngspiceStartup" not in config:
        ngspice_environment(config)
        return None
    startup = frozen(config["ngspiceStartup"])
    work.mkdir(parents=True, exist_ok=True)
    deck = work / "startup.cir"
    deck.write_text("Pinned startup observation\nR1 a 0 1k\nV1 a 0 1\n.control\nset\nquit\n.endc\n.end\n")
    proc = subprocess.run([str(ng), "-b", str(deck)], cwd=work, capture_output=True,
                          text=True, timeout=10, env=ngspice_environment(config))
    log = work / "startup.log"
    log.write_text(proc.stdout + '\n' + proc.stderr)
    observed = re.findall(r"(?m)^\s*num_threads\s+(\d+)\s*$", proc.stdout + proc.stderr)
    need(proc.returncode == 0 and len(observed) == 1 and int(observed[0]) == config["ngspiceThreads"],
         "actual ngspice thread setting differs from pinned policy")
    frozen(config["ngspiceStartup"])
    result = {"schemaVersion": "dtco.ngspice-startup.v1", "startup": config["ngspiceStartup"],
              "requestedThreads": config["ngspiceThreads"], "observedThreads": int(observed[0]),
              "userAndLocalSpiceinitAbsent": True, "log": {"path": str(log), "sha256": filehash(log)}}
    path = work.parent / "ngspice-startup.json"
    path.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    return result


def power_batch_plan(dynamic, static, size=None):
    """Partition disconnected replicas, preserving every unique condition exactly once."""
    expected = list(dynamic) + list(static)
    need(bool(dynamic) and bool(static) and len(set(expected)) == len(expected),
         "duplicate or missing power replica inventory")
    if size is None:
        batches = [("power", expected)]
    else:
        need(isinstance(size, int) and not isinstance(size, bool) and 1 <= size <= len(dynamic),
             "invalid power replica batch size")
        batches = [("power-static", list(static))] + [
            ("power-batch-%d" % (offset // size), list(dynamic[offset:offset+size]))
            for offset in range(0, len(dynamic), size)]
    validate_power_batches(expected, batches)
    return batches


def validate_power_batches(expected, batches):
    actual = [prefix for _, prefixes in batches for prefix in prefixes]
    need(bool(expected) and len(expected) == len(set(expected)) and len(actual) == len(expected)
         and bool(batches) and all(prefixes for _, prefixes in batches)
         and len({name for name, _ in batches}) == len(batches)
         and len(actual) == len(set(actual)) and set(actual) == set(expected),
         "incomplete or duplicate power batches")


def power_tables(config, cell, arcs, ports, source, model_wrapper, ng, work, timeout, timing=None):
    """Supply current in ngspice has passive sign; delivered power is -VDD*I(VDD).

    Integrate each transition after subtracting the appropriate pre/post static
    baseline, then subtract C*VDD² on output rises to leave Liberty internal
    energy. Rise/fall power follows output direction. Independent replicas start
    each edge at DC and capture its complete settling tail. VSS is common ground.
    """
    vdd = config["supplyVolts"]
    window, step = config["powerWindowSeconds"], config["powerTimeStepSeconds"]
    need(positive(window) and positive(step) and step <= min(config["slewSeconds"]) / 20 and window > max(config["slewSeconds"]) * 2, "invalid power sampling window or step")
    plateau_step = config.get("powerPlateauTimeStepSeconds", step)
    need(positive(plateau_step) and step <= plateau_step <= window / 20, "invalid power plateau step")
    need(window / plateau_step <= 100000, "power waveform exceeds sample limit")
    maximum_ramp = max(config["slewSeconds"]) / 0.6
    transition_start = power_pretransition(config)
    stop = transition_start + maximum_ramp + window
    deck = ["DTCO supply-current power", ".options method=gear maxord=2", f'.include "{model_wrapper}"', f'.include "{source}"', f'.temp {config["temperatureC"]:.17g}']
    circuit_blocks = {}
    replicas = []
    for index, (arc, slew, load, rising) in enumerate(itertools.product(arcs, config["slewSeconds"], config["loadFarads"], (True, False))):
        prefix = f"r{index}"
        block_start = len(deck)
        nodes = {p: prefix + "_" + p for p in cell["inputs"]}
        nodes[cell["output"]] = prefix + "_out"
        nodes[cell["power"]] = prefix + "_vdd"
        nodes[cell["ground"]] = "0"
        bind_body_nodes(cell, nodes)
        deck.append(f'V{prefix} {nodes[cell["power"]]} 0 {vdd:.17g}')
        for pin in cell["inputs"]:
            if pin == arc["input"]:
                ramp = slew / 0.6
                if plateau_step == step:
                    initial, final = (0, vdd) if rising else (vdd, 0)
                    points = [(0, initial), (transition_start, initial), (transition_start+ramp, final), (stop, final)]
                else:
                    # PWL breakpoints force fine solver samples through the ramp and
                    # local output response; only quiet plateaux use coarse steps.
                    fine_duration = max(100 * slew, 1e-9)
                    need(fine_duration < window / 2, "power local fine window exceeds plateau")
                    count = math.ceil(fine_duration / step)
                    need(count <= 100000, "power local waveform exceeds sample limit")
                    initial, final = (0, vdd) if rising else (vdd, 0)
                    points = [(0, initial)]
                    for fine_index in range(count + 1):
                        offset = fine_index * fine_duration / count
                        fraction = max(0.0, min(1.0, offset / ramp))
                        points.append((transition_start + offset, vdd * (fraction if rising else 1-fraction)))
                    if config.get("powerSampleMeasuredResponse", False):
                        need(timing is not None, "missing measured response for power sampling")
                        table = timing[arcs.index(arc)][1]
                        row = config["slewSeconds"].index(slew)
                        column = config["loadFarads"].index(load)
                        output_rises = rising == (arc["sense"] == "positive_unate")
                        delay_key, slew_key = (("cell_rise", "rise_transition") if output_rises
                                               else ("cell_fall", "fall_transition"))
                        delay = table[delay_key]["values"][row][column]
                        transition = table[slew_key]["values"][row][column]
                        response = ramp + delay + transition
                        if response > fine_duration:
                            horizon = 12 * response
                            interval = max(step, min(slew, transition / 1000))
                            samples = math.ceil((horizon - fine_duration) / interval)
                            need(horizon < window / 2 and samples <= 100000,
                                 "measured output response exceeds power sampling budget")
                            for i in range(1, samples + 1):
                                offset = fine_duration + (horizon - fine_duration) * i / samples
                                points.append((transition_start + offset, final))
                    points.append((transition_start + ramp, final))
                    points.append((stop, final))
                    points = sorted(dict(points).items())
                waveform = ' '.join(f'{time:.17g} {voltage:.17g}' for time, voltage in points)
                deck.append(f'V{prefix}_{pin} {nodes[pin]} 0 PWL({waveform})')
            else: deck.append(f'V{prefix}_{pin} {nodes[pin]} 0 {vdd*arc["fixed"][pin]:.17g}')
        deck.append(f'C{prefix} {nodes[cell["output"]]} 0 {load:.17g}')
        deck.append(f'X{prefix} ' + ' '.join(nodes[p] for p in ports) + ' ' + cell["name"])
        circuit_blocks[prefix] = deck[block_start:]
        replicas.append((arc, slew, load, prefix, nodes, rising))
    static = []
    for i, bits in enumerate(itertools.product((0, 1), repeat=len(cell["inputs"]))):
        prefix = f"s{i}"
        block_start = len(deck)
        nodes = {p: prefix + "_" + p for p in cell["inputs"]}
        nodes[cell["output"]] = prefix + "_out"
        nodes[cell["power"]] = prefix + "_vdd"
        nodes[cell["ground"]] = "0"
        bind_body_nodes(cell, nodes)
        deck.append(f'V{prefix} {nodes[cell["power"]]} 0 {vdd:.17g}')
        for pin, bit in zip(cell["inputs"], bits): deck.append(f'V{prefix}_{pin} {nodes[pin]} 0 {vdd*bit:.17g}')
        deck.append(f'X{prefix} ' + ' '.join(nodes[p] for p in ports) + ' ' + cell["name"])
        circuit_blocks[prefix] = deck[block_start:]
        static.append((bits, prefix, nodes))
    dynamic_prefixes = [record[3] for record in replicas]
    static_prefixes = [record[1] for record in static]
    batch_size = config.get("powerReplicaBatchSize")
    if "powerReplicaBatchSize" in config:
        need(isinstance(batch_size, int) and not isinstance(batch_size, bool) and batch_size >= 1,
             "invalid power replica batch size")
    batches = power_batch_plan(dynamic_prefixes, static_prefixes, batch_size)
    nodes_by_prefix = {record[3]: record[4] for record in replicas}
    nodes_by_prefix.update({record[1]: record[2] for record in static})
    work.mkdir(parents=True, exist_ok=True)
    plan = {"schemaVersion": "dtco.power-replica-plan.v1",
            "isolation": "Each replica has independent ideal sources and prefixed nodes; only ideal reference ground is shared.",
            "measurementWindows": power_measurement_windows(config),
            "dynamicReplicas": [{"prefix": prefix, "arc": arc, "slewSeconds": slew,
                                 "loadFarads": load, "inputRising": rising}
                                for arc, slew, load, prefix, _, rising in replicas],
            "staticReplicas": [{"prefix": prefix, "state": list(bits)} for bits, prefix, _ in static],
            "batches": [{"name": name, "replicas": prefixes} for name, prefixes in batches]}
    plan_path = work / "power-measurement-plan.json"
    if batch_size is not None:
        plan_path.write_text(json.dumps(plan, indent=2, allow_nan=False) + '\n')
    for batch_index, (name, prefixes) in enumerate(batches):
        batch_deck = list(deck) if batch_size is None else deck[:5] + [line for prefix in prefixes for line in circuit_blocks[prefix]]
        if batch_size is not None:
            # Output selection changes recording only; every checked vector is retained.
            batch_deck.append(".save " + " ".join(value for prefix in prefixes for value in
                              (f'v({nodes_by_prefix[prefix][cell["output"]]})', f'i(V{prefix})')))
        batch_deck += [".control", "set noaskquit", "set wr_singlescale", "set numdgt=15", f'tran {plateau_step:.17g} {stop:.17g}']
        for prefix in prefixes:
            batch_deck.append(f'wrdata {prefix}.dat v({nodes_by_prefix[prefix][cell["output"]]}) i(V{prefix})')
        batch_deck += ["quit", ".endc", ".end"]
        filename = work / (name + ".cir")
        filename.write_text('\n'.join(batch_deck) + '\n')
        try:
            proc = subprocess.run([str(ng), "-b", str(filename)], cwd=work, capture_output=True, text=True, timeout=timeout, env=ngspice_environment(config))
        except subprocess.TimeoutExpired:
            if batch_size is not None:
                plan["batches"][batch_index]["status"] = "TIMEOUT"
                plan_path.write_text(json.dumps(plan, indent=2, allow_nan=False) + '\n')
            raise
        log_path = work / ("ngspice.log" if batch_size is None else name + ".log")
        log_path.write_text(proc.stdout + '\n' + proc.stderr)
        need(proc.returncode == 0 and not re.search(r"(?im)^\s*(?:error|fatal|(?:run|tran) simulation\(s\) aborted|doAnalyses:|timestep too small)", proc.stdout + proc.stderr), "power ngspice failed")
        need(all((work / (prefix + ".dat")).is_file() for prefix in prefixes), "power batch omitted waveform")
        if batch_size is not None:
            plan["batches"][batch_index]["status"] = "MEASURED"
            plan_path.write_text(json.dumps(plan, indent=2, allow_nan=False) + '\n')
    need({path.stem for path in work.glob("*.dat")} == set(dynamic_prefixes + static_prefixes),
         "power waveform inventory differs from declared replicas")
    def read(prefix):
        rows = [[float(x) for x in line.split()] for line in (work / (prefix + ".dat")).read_text().splitlines()]
        need(10 < len(rows) <= 1000000 and all(len(row) == 3 and all(math.isfinite(x) for x in row) for row in rows), "invalid power waveform")
        return rows
    def sample(rows, t):
        times = [r[0] for r in rows]
        i = bisect.bisect_left(times, t)
        need(0 < i < len(rows), "power waveform lacks sample")
        a, b = rows[i-1], rows[i]
        f = (t-a[0])/(b[0]-a[0])
        return [t, *(a[k]+f*(b[k]-a[k]) for k in (1, 2))]
    def integrate(rows, start, end, baseline_before, baseline_after, switch):
        points = [sample(rows, start)] + [r for r in rows if start < r[0] < end] + [sample(rows, end)]
        energy = 0.0
        for a, b in zip(points, points[1:]):
            mid = (a[0]+b[0])/2
            baseline = baseline_before if mid < switch else baseline_after
            energy += ((-vdd*a[2]-baseline) + (-vdd*b[2]-baseline)) * (b[0]-a[0]) / 2
        return energy
    def settled(rows, end, expected, baseline=None, span=None):
        # Check a plateau, not only a single output sample: a slow internal node
        # may leave the output near a rail while the supply still draws transient current.
        samples = [sample(rows, end - (window if span is None else span) * fraction) for fraction in (0.2, 0.1, 0)]
        need(all(abs(row[1] - expected*vdd) <= 0.1*vdd for row in samples), "output unsettled or incorrect")
        powers = [-vdd*row[2] for row in samples]
        reference = powers[-1] if baseline is None else baseline
        tolerance = max(1e-12, abs(reference) * 0.05)
        need(all(abs(value-reference) <= tolerance for value in powers), "supply current did not settle")
        return powers[-1]
    leakage = {}
    for bits, prefix, nodes in static:
        key = ''.join(map(str, bits))
        expected = cell["truthTable"][key]
        power = settled(read(prefix), stop - window * 0.1, expected)
        need(math.isfinite(power) and power >= 0, "invalid static supply leakage")
        leakage[key] = power
    table = {}
    for arc, slew, load, prefix, nodes, rising in replicas:
        rows = read(prefix)
        lo_bits = ''.join(str(arc["fixed"].get(p, 0)) for p in cell["inputs"])
        hi_bits = ''.join(str(arc["fixed"].get(p, 1)) for p in cell["inputs"])
        before_bits, after_bits = (lo_bits, hi_bits) if rising else (hi_bits, lo_bits)
        before, after = cell["truthTable"][before_bits], cell["truthTable"][after_bits]
        baseline_before, baseline_after = leakage[before_bits], leakage[after_bits]
        settled(rows, transition_start - step, before, baseline_before, span=transition_start)
        end = stop - window * 0.1
        settled(rows, end, after, baseline_after)
        energy = integrate(rows, transition_start, end, baseline_before, baseline_after,
                           transition_start + slew / 1.2) - (load * vdd * vdd if after else 0)
        need(math.isfinite(energy), "nonfinite supply energy")
        key = (arc["input"], tuple(arc["fixed"].values()))
        record = table.setdefault(key, {"rise_power": [], "fall_power": []})
        record["rise_power" if after else "fall_power"].append(energy)
    for record in table.values():
        for key in ("rise_power", "fall_power"):
            values = record[key]
            record[key] = {"index_1": config["slewSeconds"], "index_2": config["loadFarads"], "values": [values[i:i+len(config["loadFarads"])] for i in range(0, len(values), len(config["loadFarads"]))]}
    return table, leakage

def check_arc(result, arc, cell, slews, loads):
    quality = result.get("quality", {})
    runtime = quality.get("runtime_breakdown", {})
    need(runtime.get("simulation_calls", 0) > 0 and runtime.get("simulation_failures", 0) == 0 and runtime.get("simulation_successes", 0) == runtime.get("simulation_calls", 0) and not quality.get("errors"), "LibCharX simulations failed")
    matches = [x for x in result.get("timing", []) if x.get("related_pin") == arc["input"] and x.get("pin") == cell["output"]]
    need(len(matches) == 1 and matches[0].get("timing_sense") == arc["sense"], "measured arc differs from truth table")
    timing = matches[0]
    for key in ("cell_rise", "cell_fall", "rise_transition", "fall_transition"):
        table = timing.get(key, {})
        rows = table.get("values", [])
        need(table.get("index_1") == slews and table.get("index_2") == loads and len(rows) == len(slews) and all(len(row) == len(loads) and all(positive(x) for x in row) for row in rows), "invalid or incomplete measured table")
    return timing
def validate_load_definition(config):
    definition = config.get("loadDefinition")
    if definition is None:
        return
    need(isinstance(definition, dict) and definition.get("method") == "FO4", "unsupported load definition")
    rise, fall = definition.get("referenceRiseCapacitanceFarads"), definition.get("referenceFallCapacitanceFarads")
    reference, ramp = definition.get("referenceCapacitanceFarads"), definition.get("fullRampSeconds")
    need(all(positive(x) for x in (rise, fall, reference, ramp)) and reference == max(rise, fall)
         and definition.get("multiplier") == 4 and valid_name(definition.get("referenceCell"))
         and valid_name(definition.get("referenceInput"))
         and re.fullmatch(r"[0-9a-f]{64}", definition.get("referenceArtifactSha256", "")) is not None,
         "invalid independently measured FO4 reference")
    need(len(config["loadFarads"]) == 1 and math.isclose(config["loadFarads"][0], 4 * reference, rel_tol=1e-12)
         and len(config["slewSeconds"]) == 1 and math.isclose(config["slewSeconds"][0], 0.6 * ramp, rel_tol=1e-12),
         "FO4 load or full-ramp slew differs from fixed measurement grid")

def measured_delay_summary(config, cells):
    """Comparable measured delay includes delay tables, never output transition tables."""
    worst = max(value for _, _, timing, _, _, _ in cells for _, measured in timing
                for key in ("cell_rise", "cell_fall") for row in measured[key]["values"] for value in row)
    need(positive(worst), "missing measured cell delay")
    identity = {"schemaVersion": "dtco.libchar-identity.v1",
                "cells": [{**{key: cell[key] for key in ("name", "inputs", "output", "power", "ground", "function", "truthTable")},
                           "bodyPins": cell.get("bodyPins", {}), "arcs": arcs_for(cell)}
                          for cell in sorted(config["cells"], key=lambda cell: cell["name"])],
                **{key: config[key] for key in ("slewSeconds", "loadFarads", "supplyVolts", "temperatureC", "modelSection")},
                "thresholds": {"inputDelayPct": 50, "outputDelayPct": 50, "slewLowerPct": 20, "slewUpperPct": 80},
                "slewConvention": "Liberty 20-80 percent transition seconds; full linear ramp is slewSeconds/0.6",
                "loadDefinition": config.get("loadDefinition", {"method": "fixed configured capacitance"}),
                "nativeEnvironment": {"OMP_NUM_THREADS": "1"},
                "powerSampling": {"method": "Gear2 independent DC-initialized single-edge replicas; fine PWL transition breakpoints and adaptive plateau",
                                  "windowSeconds": config["powerWindowSeconds"], "transitionStepSeconds": config["powerTimeStepSeconds"],
                                  "plateauStepSeconds": config.get("powerPlateauTimeStepSeconds", config["powerTimeStepSeconds"])},
                "spiceScale": config.get("spiceScale"), "modelEntrySha256": config["modelEntry"]["sha256"],
                "modelSha256": sorted(item["sha256"] for item in config["models"])}
    if "powerPretransitionSeconds" in config:
        identity["powerSampling"]["measurementWindows"] = power_measurement_windows(config)
    if "ngspiceStartup" in config:
        identity["nativeEnvironment"]["SPICE_SCRIPTS_SHA256"] = config["ngspiceStartup"]["sha256"]
        identity["nativeEnvironment"]["num_threads"] = config["ngspiceThreads"]
    if "powerReplicaBatchSize" in config:
        identity["powerSampling"]["replicaBatchSize"] = config["powerReplicaBatchSize"]
        identity["powerSampling"]["savedVectors"] = "output voltage and ideal supply current only"
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"worstCellDelayNs": worst * 1e9, "characterizationIdentity": identity,
            "characterizationIdentitySha256": hashlib.sha256(canonical.encode()).hexdigest(),
            "characterizationIdentityCanonicalJson": canonical}

def run(config, output, libroot, ngspice, timeout):
    global _active_worker
    root = Path(libroot).resolve(strict=True)
    need((root / "libcharx/characterizer.py").is_file(), "LibCharX unavailable")
    ng = Path(ngspice).resolve(strict=True)
    need(ng.is_file() and os.access(ng, os.X_OK), "ngspice unavailable")
    ng_hash = filehash(ng)
    sources = {str(p.relative_to(root)): filehash(p) for p in sorted((root / "libcharx").rglob("*.py"))}
    need(positive(timeout), "invalid timeout")
    slews = number_array(config["slewSeconds"], "slewSeconds")
    loads = number_array(config["loadFarads"], "loadFarads")
    validate_load_definition(config)
    need(positive(config["supplyVolts"]) and isinstance(config["temperatureC"], (int, float)) and not isinstance(config["temperatureC"], bool) and math.isfinite(config["temperatureC"]) and config["temperatureC"] > -273.15, "invalid conditions")
    need(config.get("spiceScale") in (None, "1u"), "unsupported SPICE geometry scale")
    models = [frozen(x) for x in config["models"]]
    entry = frozen(config["modelEntry"])
    need(entry in models, "model entry must be in closure")
    section = config["modelSection"]
    need(section is None or valid_name(section), "invalid model section")
    lef = frozen(config["lef"])
    cells = config["cells"]
    need(isinstance(cells, list) and cells and len({c["name"] for c in cells}) == len(cells), "invalid cells")
    out = Path(output).resolve()
    need(not out.exists() or (out.is_dir() and not any(out.iterdir())), "output directory must be empty")
    out.mkdir(parents=True, exist_ok=True)
    startup_observation = verify_ngspice_startup(config, ng, out / "startup-preflight")
    result_cells = []
    # Reuse repository's SPICE safety checks and native config conventions.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ppa"))
    from characterize import inspect_spice, statements, config as native_config
    common = Path(os.path.commonpath([str(p.parent) for p in models]))
    for model in models: inspect_spice(model, common, set(models))
    for cell_index, cell in enumerate(cells):
        need(isinstance(cell["function"], str) and re.fullmatch(r"[A-Za-z0-9_!&|^() ]+", cell["function"]), "invalid function")
        source = frozen(cell["netlist"])
        inspect_spice(source, source.parent, set(models), True)
        headers = [line.split() for line in statements(source.read_text()) if line.lower().startswith(".subckt ")]
        headers = [h for h in headers if len(h) > 1 and h[1] == cell["name"]]
        need(len(headers) == 1, "exact source subcircuit absent or duplicated")
        bodies = pin_mapping(cell, headers[0][2:])
        area = lef_area(lef.read_text(), cell["name"])
        arcs = arcs_for(cell)
        timing = []
        capacitances = {}
        batches = arc_batches(arcs)
        measured_batches = {}
        for arc_index, arc in enumerate(arcs):
            work = out / ("cell-%d-arc-%d" % (cell_index, arc_index))
            work.mkdir(parents=True, exist_ok=True)
            model_wrapper = work / "model.spice"
            model_wrapper.write_text(".param fnoicor=0 sw_stat_mismatch=0\n" +
                                     (".option scale=1u\n" if config.get("spiceScale") else "") +
                                     (f'.lib "{entry}" {section}' if section else f'.include "{entry}"') + '\n')
            # Each native batch measures one known sensitization per input;
            # reuse preserves every conditional arc in the emitted Liberty.
            selected = batches[arc_index]
            batch_key = json.dumps(selected, sort_keys=True)
            p = {"vddVolts": config["supplyVolts"], "vssVolts": 0, "temperatureC": config["temperatureC"], "corner": "tt", "topModule": cell["name"],
                 "inputs": cell["inputs"], "outputPin": cell["output"], "powerPins": [cell["power"], *(pin for pin, rail in bodies.items() if rail == cell["power"])],
                 "groundPins": [cell["ground"], *(pin for pin, rail in bodies.items() if rail == cell["ground"])],
                 "function": cell["function"], "slewSeconds": slews, "loadFarads": loads,
                 "arcs": [{"input": pin, "fixedInputs": fixed} for pin, fixed in selected.items()]}
            cfg = native_config(p, source, model_wrapper, str(ng), work / "native", work / "result", area)
            cfgpath = work / "config.json"
            cfgpath.write_text(json.dumps(cfg, allow_nan=False))
            if batch_key not in measured_batches:
                cmd = [sys.executable, str(Path(__file__).resolve()), "--worker", str(cfgpath), "--libcharx-root", str(root)]
                for item in [*config["models"], config["modelEntry"], config["lef"], cell["netlist"]]: frozen(item)
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True, env=ngspice_environment(config))
                _active_worker = proc
                try:
                    stdout, stderr = proc.communicate(timeout=timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.communicate()
                    raise TimeoutError("LibCharX worker timed out")
                finally:
                    _active_worker = None
                (work / "worker.log").write_text(stdout + '\n' + stderr)
                need(proc.returncode == 0, "LibCharX worker failed; see worker.log")
                result = json.loads((work / "result.json").read_text())
                measured_batches[batch_key] = result
            else:
                result = measured_batches[batch_key]
                (work / "worker.log").write_text("Reused identical measured native sensitization batch\n")
            need(len(result) == 1 and result[0]["cell_name"] == cell["name"], "unexpected LibCharX cell")
            timing.append((arc, check_arc(result[0], arc, cell, slews, loads)))
            cap = result[0].get("capacitance", {}).get(arc["input"], {})
            need(cap.get("measurement_source") == "ngspice_source_charge" and positive(cap.get("rise_capacitance")) and positive(cap.get("fall_capacitance")), "missing measured input capacitance")
            previous = capacitances.get(arc["input"], cap)
            capacitances[arc["input"]] = {key: max(cap[key], previous[key]) for key in ("rise_capacitance", "fall_capacitance")}
        powers, leakage = power_tables(config, cell, arcs, headers[0][2:], source, model_wrapper, ng, out / ("cell-%d-power" % cell_index), timeout, timing)
        result_cells.append((cell, area, timing, capacitances, powers, leakage))
    for item in [*config["models"], config["modelEntry"], config["lef"], *(c["netlist"] for c in cells)]: frozen(item)
    need(filehash(ng) == ng_hash and sources == {str(p.relative_to(root)): filehash(p) for p in sorted((root / "libcharx").rglob("*.py"))}, "native tools changed during characterization")
    if "ngspiceStartup" in config: frozen(config["ngspiceStartup"])
    liberty = emit(config, result_cells)
    (out / "characterized.lib").write_text(liberty)
    (out / "manifest.json").write_text(json.dumps({"schemaVersion": "dtco.libchar.v1", **measured_delay_summary(config, result_cells), **({"ngspiceStartup": startup_observation} if startup_observation is not None else {}), "libertySha256": filehash(out / "characterized.lib"), "power": {"method": "ngspice delivered supply current integral less piecewise static baseline and output-rise C*VDD^2", "energyUnit": "pJ", "leakageUnit": "nW", "signConvention": "delivered current is -I(VDD)", "qualification": "transient simulation estimate; not signoff"}, "area": "matching LEF SIZE", "inputs": config, "ngspiceSha256": ng_hash, "libcharxSourceHashes": sources, "cells": [{"name": c["name"], "areaUm2": a, "arcCount": len(t)} for c, a, t, _, _, _ in result_cells]}, indent=2) + '\n')
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input")
    parser.add_argument("--output")
    parser.add_argument("--libcharx-root", required=True)
    parser.add_argument("--ngspice")
    parser.add_argument("--timeout", type=float, default=900)
    parser.add_argument("--worker")
    args = parser.parse_args()
    if args.worker:
        sys.path.insert(0, str(Path(args.libcharx_root).resolve()))
        from libcharx.config import LibCharXConfig
        from libcharx.characterizer import Characterizer
        cfg = json.loads(Path(args.worker).read_text())
        with redirect_stdout(sys.stderr):
            result = Characterizer(LibCharXConfig.model_validate(cfg)).run()
        (Path(args.worker).parent / "result.json").write_text(json.dumps(result, allow_nan=False))
    else:
        need(args.input and args.output and args.ngspice, "input, output and ngspice required")
        run(json.loads(Path(args.input).read_text()), args.output, args.libcharx_root, args.ngspice, args.timeout)
if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _terminate_worker)
    signal.signal(signal.SIGINT, _terminate_worker)
    try: main()
    except Exception as exc:
        print("characterization unavailable: " + str(exc), file=sys.stderr)
        sys.exit(1)
