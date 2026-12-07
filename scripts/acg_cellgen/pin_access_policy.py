#!/usr/bin/env python3
"""Synthetic SKY130 AP policy v2; no native/LEF binding or physical qualification."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path

SCHEMA = "acg.external-access-policy.v2"
PROFILE = "sky130_research_future_m1m2_ap_v2"
GRID_ORIGIN = [230, 170]
GRID_PITCH = [460, 340]
HALF = {"M1": (160, 130), "M2": (130, 160), "VIA1": (75, 75)}
SPACING = {"M1": 140, "M2": 140, "VIA1": 170}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def integer(value):
    if type(value) is not int:
        raise ValueError("integer nanometres/indices required")
    return value


def xy(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("integer XY pair required")
    return [integer(x) for x in value]


def rect(value):
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError("rectangle requires four integer coordinates")
    x0, y0, x1, y1 = map(integer, value)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("positive rectangle area required")
    return [x0, y0, x1, y1]


def covered(target, regions):
    """Exact rectangle-union coverage, including seams and holes."""
    x0, y0, x1, y1 = target
    xs = sorted({x0, x1} | {v for r in regions for v in (max(x0, r[0]), min(x1, r[2])) if x0 < v < x1})
    for left, right in zip(xs, xs[1:]):
        intervals = sorted((max(y0, r[1]), min(y1, r[3])) for r in regions if r[0] <= left and r[2] >= right and r[3] > y0 and r[1] < y1)
        end = y0
        for low, high in intervals:
            if low > end:
                return False
            end = max(end, high)
        if end < y1:
            return False
    return True


def connected_rectangles(regions):
    """Positive shared edge/area connects; a point contact does not establish M1 continuity."""
    if not regions:
        return False
    reached, pending = {0}, [0]
    while pending:
        a = regions[pending.pop()]
        for index, b in enumerate(regions):
            dx, dy = min(a[2], b[2])-max(a[0], b[0]), min(a[3], b[3])-max(a[1], b[1])
            if index not in reached and ((dx > 0 and dy >= 0) or (dy > 0 and dx >= 0)):
                reached.add(index)
                pending.append(index)
    return len(reached) == len(regions)


def separated(a, b, space):
    # Conservative rectangle screen, not full PDK DRC/notch analysis.
    return a[2] + space <= b[0] or b[2] + space <= a[0] or a[3] + space <= b[1] or b[3] + space <= a[1]


def box_at(x, y, layer):
    dx, dy = HALF[layer]
    return [x - dx, y - dy, x + dx, y + dy]


def compatible(a, b):
    layers = HALF if a["net"] != b["net"] else ("VIA1",)
    return all(separated(a["landingWindowsNm"][layer], b["landingWindowsNm"][layer], SPACING[layer]) for layer in layers)


def select_access_points(request):
    if request.get("schemaVersion") != SCHEMA or request.get("geometryProfile") != PROFILE:
        raise ValueError("unsupported policy schema/geometry profile")
    if request.get("units") != "nm":
        raise ValueError("explicit nm units required")
    count, phase = request.get("pinAccessCount"), request.get("pinOffsetPhase")
    if type(count) is not int or count not in (1, 2) or type(phase) is not int or phase not in (0, 1):
        raise ValueError("count1/2 and phase0/1 required")
    row, grid, ports = request["row"], request["globalGrid"], request["ports"]
    origin = xy(row["originNm"])
    width, height = (integer(row[k]) for k in ("widthNm", "heightNm"))
    if min(width, height) <= 0:
        raise ValueError("positive row dimensions required")
    if "localTrackPitchNm" in row or "signalTrackIndices" in row:
        raise ValueError("obsolete local-track phase fields are not supported")
    if xy(grid["originNm"]) != GRID_ORIGIN or xy(grid["pitchNm"]) != GRID_PITCH:
        raise ValueError("installed global grid must be x=230+460k,y=170+340k nm")
    if not ports or any(not isinstance(n, str) or not n or role not in ("SIGNAL", "POWER", "GROUND", "BODY") for n, role in ports.items()):
        raise ValueError("explicit signal/PG/body port roles required")
    output = {
        "schemaVersion": SCHEMA, "qualification": "NOT_QUALIFIED_PROTOTYPE",
        "productionBindingImplemented": False, "geometryProfile": PROFILE, "units": "nm",
        "requestedSelectedCount": count, "phase": phase, "row": row, "globalGrid": grid,
        "countMeaning": "selected/exported windows; not maximum physical/potential access count",
        "potentialCountScope": "qualified supplied candidate intersections only; pool completeness unproven",
        "connectivityScope": "caller-supplied net-resolved components; not independently extracted by this helper",
        "clearanceScope": "supplied geometry and conservative rectangle screens; not full PDK DRC/notch/boundary-clearance proof",
        "phaseDefinition": "global k=(Ynm-170)/340; k modulo 2 equals phase; row origin does not alter grid",
        "accessMeaning": "connected existing M1 landing plus clear hypothetical future VIA1 cut and M2 landing; no existing via required",
        "existingViaReuseSupported": False,
        "sourceGeometrySha256": digest({k: request.get(k, []) for k in ("components", "candidates", "obstacles")}),
        "signals": {}, "excludedPorts": [n for n, role in ports.items() if role != "SIGNAL"]}
    if row["orientation"] != "R0":
        output.update(status="unavailable", reason="UNSUPPORTED_ROW_ORIENTATION")
        return output
    components, obstacles = {}, []
    for component in request["components"]:
        if not isinstance(component["id"], str) or not component["id"] or component["id"] in components:
            raise ValueError("unique connected component identities required")
        if not isinstance(component["net"], str) or not component["net"]:
            raise ValueError("unambiguous connected-component net required")
        geometry = component["geometry"]
        if "M1" not in geometry or any(layer not in HALF for layer in geometry):
            raise ValueError("M1 geometry required; only M1/M2/VIA1 supported")
        for layer, regions in geometry.items():
            for value in regions:
                rect(value)
                obstacles.append({"net": component["net"], "componentId": component["id"], "layer": layer, "rectNm": value, "blocking": False})
        if geometry["M1"] and not connected_rectangles(geometry["M1"]):
            raise ValueError("declared M1 component is geometrically disconnected/point-connected")
        components[component["id"]] = component
    for obstacle in request.get("obstacles", []):
        if obstacle["layer"] not in HALF or type(obstacle.get("blocking", False)) is not bool:
            raise ValueError("supported obstacle layer and boolean blocking required")
        if not isinstance(obstacle.get("net"), str) and not obstacle.get("blocking", False):
            raise ValueError("obstacle needs explicit net or blocking=true for fixed/unknown geometry")
        rect(obstacle["rectNm"])
        obstacles.append(obstacle)
    candidates = request["candidates"]
    claims = {}
    for candidate in candidates:
        center = tuple(xy(candidate["centerNm"]))
        if candidate["net"] not in ports or ports[candidate["net"]] != "SIGNAL":
            raise ValueError("candidate must name an explicit SIGNAL port")
        claims.setdefault(center, set()).add((candidate["net"], candidate["componentId"]))
    bounds = [origin[0], origin[1], origin[0] + width, origin[1] + height]
    pools = {}
    for net, role in ports.items():
        if role != "SIGNAL":
            continue
        observed, rejected, seen = [], [], set()
        for candidate in (c for c in candidates if c["net"] == net):
            x, y = xy(candidate["centerNm"])
            reason = None
            if (x - GRID_ORIGIN[0]) % GRID_PITCH[0] or (y - GRID_ORIGIN[1]) % GRID_PITCH[1]:
                reason = "OFF_INSTALLED_GLOBAL_TRACK_INTERSECTION"
            if len(claims[(x, y)]) != 1:
                reason = reason or "AMBIGUOUS_NET_OR_COMPONENT_AT_CENTER"
            component = components.get(candidate["componentId"])
            if not component or component["net"] != net:
                reason = reason or "WRONG_OR_MISSING_CONNECTED_NET_COMPONENT"
            boxes = {layer: box_at(x, y, layer) for layer in HALF}
            if any(b[0] < bounds[0] or b[1] < bounds[1] or b[2] > bounds[2] or b[3] > bounds[3] for b in boxes.values()):
                reason = reason or "LANDING_OUTSIDE_ROW_BOUNDARY"
            if component and not covered(boxes["M1"], component["geometry"]["M1"]):
                reason = reason or "MISSING_CONNECTED_M1_LANDING_COVERAGE"
            for obstacle in obstacles:
                layer = obstacle["layer"]
                disconnected_m1 = layer == "M1" and obstacle.get("componentId") != candidate["componentId"]
                blocks = obstacle.get("blocking", False) or layer == "VIA1" or obstacle["net"] != net or disconnected_m1
                if blocks and not separated(boxes[layer], obstacle["rectNm"], SPACING[layer]):
                    reason = reason or ("EXISTING_CUT_CLEARANCE" if layer == "VIA1" else "BLOCKED_" + layer + "_LANDING_CLEARANCE")
            if (x, y) in seen:
                reason = reason or "DUPLICATE_PHYSICAL_ACCESS_CENTER"
            if reason:
                rejected.append({"candidate": candidate, "reason": reason})
                continue
            seen.add((x, y))
            observed.append({
                "net": net, "centerNm": [x, y],
                "rowLocalCenterNm": [x-origin[0], y-origin[1]],
                "globalXTrackIndex": (x-230)//460, "globalYTrackIndex": (y-170)//340,
                "componentId": component["id"], "sourceComponentSha256": digest(component),
                "connectedM1Geometry": component["geometry"]["M1"],
                "landingWindowsNm": boxes, "futureCutAndM2Only": True})
        allowed = sorted((w for w in observed if w["globalYTrackIndex"] % 2 == phase), key=lambda w: (w["centerNm"][1], w["centerNm"][0]))
        pools[net] = [list(group) for group in itertools.combinations(allowed, count) if all(compatible(a, b) for a, b in itertools.combinations(group, 2))]
        output["signals"][net] = {
            "status": "unavailable", "reason": "INSUFFICIENT_DISTINCT_PHASE_LEGAL_SPACED_ACCESS_WINDOWS",
            "totalQualifiedPotentialCount": len(observed), "phaseQualifiedPotentialCount": len(allowed),
            "selectedCount": 0, "witnesses": [], "rejectedCandidates": rejected}
    nets = list(pools)
    def choose(index, picked):
        if index == len(nets):
            return picked
        for group in pools[nets[index]]:
            previous = [a for g in picked for a in g]
            if all(compatible(a, b) for a in previous for b in group):
                answer = choose(index+1, picked+[group])
                if answer is not None:
                    return answer
        return None
    selected = choose(0, []) if nets else None
    if selected is not None:
        for net, group in zip(nets, selected):
            output["signals"][net].update(status="available", reason=None, selectedCount=len(group), witnesses=group)
        output["status"] = "available"
    else:
        output["status"] = "unavailable"
        if nets and all(pools[n] for n in nets):
            output["reason"] = "NO_MUTUALLY_CLEAR_MULTI_SIGNAL_ASSIGNMENT"
            for signal in output["signals"].values():
                signal["reason"] = output["reason"]
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    request_path, output_path = Path(args.request), Path(args.output)
    if not request_path.is_absolute() or not output_path.is_absolute() or output_path.exists():
        raise ValueError("absolute request and new output required")
    result = select_access_points(json.loads(request_path.read_text()))
    result["requestSha256"] = hashlib.sha256(request_path.read_bytes()).hexdigest()
    result["helperSha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    output_path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"status": result["status"], "qualification": result["qualification"]}))
    return 0 if result["status"] == "available" else 2


if __name__ == "__main__":
    raise SystemExit(main())

