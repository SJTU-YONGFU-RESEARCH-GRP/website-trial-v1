"""Opt-in filtering of real OpenDB access points; never creates access points.

Run inside OpenROAD Python: set ROUTER_ACCESS_ARGS to a JSON argv array and
execute this file with openroad -python. No policy means byte-identical copy.
Fresh-process detailed_route -no_pin_access is mandatory after a treatment.
This is an experimental router-AP count, not a continuous-metal AP maximum.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

MACRO_PROPERTY = "ACG_ROUTER_ACCESS_V2"
PIN_PROPERTY = "ACG_ROUTER_PIN_V2"
SCHEMA = "acg.router-access-policy.v2"
GRID = {"xOrigin": 230, "xPitch": 460, "yOrigin": 170, "yPitch": 340}
GEOMETRY_PROFILE = "sky130-9t-origin0-m1m2-pr.v1"
SELECTED_SITE_PROFILE = "sky130-7t-origin0-selected-site-v1"
DIRECTIONS = ("NORTH", "SOUTH", "EAST", "WEST", "UP", "DOWN")


class PolicyError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise PolicyError(message)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def encode_policy(value):
    return "v2:" + base64.urlsafe_b64encode(json.dumps(
        value, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_policy(text):
    require(isinstance(text, str) and text.startswith("v2:"), "unsupported encoding")
    try:
        raw = text[3:]
        value = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4),
                                          altchars=b"-_", validate=True))
    except (ValueError, UnicodeError) as exc:
        raise PolicyError("invalid policy encoding") from exc
    keys = {"schemaVersion", "count", "phase", "globalGridNm", "gdsSha256",
            "profileSha256", "vectorSha256", "masterGeometrySha256", "signalPins", "unannotatedLefSha256", "nativeAccessSha256", "selectionMode", "geometryProfile"}
    require(isinstance(value, dict) and set(value) == keys, "policy keys mismatch")
    require(value["schemaVersion"] == SCHEMA, "unsupported policy schema")
    require(value["selectionMode"] == "exact-native-centers" and value["geometryProfile"] in (GEOMETRY_PROFILE, SELECTED_SITE_PROFILE), "unsupported native selection contract")
    require(type(value["count"]) is int and value["count"] in (1, 2), "count must be 1 or 2")
    require(type(value["phase"]) is int and value["phase"] in (0, 1), "phase must be 0 or 1")
    if value["geometryProfile"] == SELECTED_SITE_PROFILE:
        require(value["count"] == 1 and value["phase"] == 0, "unsupported selected-site count/phase")
    require(value["globalGridNm"] == GRID and all(
        type(x) is int for x in value["globalGridNm"].values()), "locked grid mismatch")
    require(isinstance(value["signalPins"], list) and value["signalPins"]
            and all(isinstance(x, str) and re.fullmatch(r"[^\s;]+", x) for x in value["signalPins"])
            and value["signalPins"] == sorted(set(value["signalPins"])), "invalid signal pin names")
    for name in ("gdsSha256", "profileSha256", "vectorSha256", "masterGeometrySha256", "unannotatedLefSha256", "nativeAccessSha256"):
        require(isinstance(value[name], str) and re.fullmatch("[0-9a-f]{64}", value[name]),
                "invalid " + name)
    return value


def parse_lef_policies(text):
    """Read only our bounded single-line string properties, including PIN scope.

    Installed lefin retains MACRO custom properties but drops PIN properties.
    Never infer pin policy from DIRECTION or inject synthetic OpenDB properties.
    """
    policies, macro, pin = {}, None, None
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"MACRO [^\s;]+", stripped):
            macro = stripped.split()[1]
            require(macro not in policies, "duplicate LEF macro")
            policies[macro] = {"raw": None, "pins": {}}
        elif macro and re.fullmatch(r"PIN [^\s;]+", stripped):
            require(pin is None, "nested LEF pin")
            pin = stripped.split()[1]
        elif macro and stripped == "END " + (pin or macro):
            if pin is not None:
                pin = None
            else:
                macro = None
        elif stripped.startswith("PROPERTY " + MACRO_PROPERTY + " ") or stripped.startswith(
                "PROPERTY " + PIN_PROPERTY + " "):
            match = re.fullmatch(r'PROPERTY (\w+) "([^"\\]*)"\s*;', stripped)
            require(match is not None and macro is not None, "unsupported policy LEF syntax")
            name, value = match.groups()
            if name == MACRO_PROPERTY:
                require(pin is None and policies[macro]["raw"] is None,
                        "misplaced or duplicate macro property")
                policies[macro]["raw"] = value
            else:
                require(pin is not None and pin not in policies[macro]["pins"],
                        "misplaced or duplicate pin property")
                policies[macro]["pins"][pin] = value
    require(macro is None and pin is None, "unterminated LEF scope")
    return policies


def unannotated_lef(text):
    """Remove only this policy's declarations/properties; retain other LEF bytes."""
    output, definitions = [], None
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped == "PROPERTYDEFINITIONS":
            require(definitions is None, "nested property definitions")
            definitions = [line]
        elif definitions is not None:
            if stripped == "END PROPERTYDEFINITIONS":
                if any(x.strip() for x in definitions[1:]):
                    output.extend(definitions + [line])
                definitions = None
            elif not re.fullmatch(r"(MACRO ACG_ROUTER_ACCESS_V2|PIN ACG_ROUTER_PIN_V2) STRING ;",
                                  stripped):
                definitions.append(line)
        elif not (stripped.startswith("PROPERTY " + MACRO_PROPERTY + " ")
                  or stripped.startswith("PROPERTY " + PIN_PROPERTY + " ")):
            output.append(line)
    require(definitions is None, "unterminated property declarations")
    return "".join(output)


def choose(records, count, phase):
    """Records are actual active-pattern APs, in DBU=nm, already oriented by PA."""
    eligible = []
    for item in records:
        x, y = item["globalNm"]
        if (item["layer"] == "met1" and "UP" in item["directions"]
                and item["lowType"] == "OnGrid" and item["highType"] == "OnGrid"
                and (x - GRID["xOrigin"]) % GRID["xPitch"] == 0
                and (y - GRID["yOrigin"]) % GRID["yPitch"] == 0
                and ((y - GRID["yOrigin"]) // GRID["yPitch"]) % 2 == phase):
            eligible.append(item)
    eligible.sort(key=lambda a: (a["globalNm"][1], a["globalNm"][0], a["id"]))
    require(len({tuple(a["globalNm"]) for a in eligible}) == len(eligible),
            "ambiguous duplicate active centers")
    require(len(eligible) >= count, "insufficient eligible actual access points")
    return eligible[:count], eligible


def global_point(point, location, orientation):
    # PA stores orientation-class coordinates. DRT adds bbox lower-left location;
    # applying the full OpenDB transform a second time is incorrect for MX.
    require(orientation in ("R0", "MX"), "unsupported orientation")
    require(len(point) == len(location) == 2, "invalid coordinate")
    return [point[0] + location[0], point[1] + location[1]]


def parse_active_dump(text):
    records = []
    inst = pin = bbox = None
    for line in text.splitlines():
        if not line:
            continue
        if line.startswith("Inst: "):
            inst, pin, bbox = line[6:], None, None
        elif line.startswith("  iterm: "):
            require(inst is not None, "dump term without instance")
            pin, bbox = line[9:], None
        elif (m := re.fullmatch(r"    pin \((-?\d+), (-?\d+)\):", line)):
            require(pin is not None, "dump pin without term")
            bbox = tuple(map(int, m.groups()))
        elif (m := re.fullmatch(r"      ap \((-?\d+), (-?\d+)\) layer=(\S+) "
                               r"type=(\S+)/(\S+) (.*)", line)):
            require(bbox is not None, "dump AP without pin")
            x, y, layer, low, high, directions = m.groups()
            dirs = directions.split()
            require(len(set(dirs)) == len(dirs) and set(dirs) <= set(DIRECTIONS),
                    "unknown dump direction")
            records.append({"instance": inst, "pin": pin, "bbox": bbox,
                            "point": [int(x), int(y)], "layer": layer,
                            "lowType": low, "highType": high,
                            "directions": [d for d in DIRECTIONS if d in dirs]})
        else:
            raise PolicyError("unrecognized active-pattern dump: " + line)
    return records


def rectangle(box):
    return [box.xMin(), box.yMin(), box.xMax(), box.yMax()]


def master_geometry(master):
    def shape(box):
        layer = box.getTechLayer()
        require(layer is not None, "unsupported via geometry in master")
        return [layer.getName(), rectangle(box)]
    return {"name": master.getName(), "width": master.getWidth(),
            "height": master.getHeight(), "origin": list(master.getOrigin()),
            "pins": {t.getName(): {"io": str(t.getIoType()), "signal": str(t.getSigType()),
                     "ports": [sorted(shape(s) for s in p.getGeometry()) for p in t.getMPins()]}
                     for t in master.getMTerms()},
            "obs": sorted(shape(s) for s in master.getObstructions())}


def ap_record(ap):
    return {"id": ap.getId(), "point": list(ap.getPoint()),
            "layer": ap.getLayer().getName(),
            "directions": [d for d in DIRECTIONS if ap.hasAccess(d)]}


def signature(record):
    return (tuple(record["point"]), record["layer"], tuple(record["directions"]))


def property_value(odb, obj, name):
    prop = odb.dbStringProperty.find(obj, name)
    return prop.getValue() if prop is not None else None


def validate_tracks(block, tech):
    observed = {}
    for layer_name, axis, origin, pitch in (("met2", "X", 230, 460),
                                            ("met1", "Y", 170, 340)):
        track = block.findTrackGrid(tech.findLayer(layer_name))
        require(track is not None, "missing routing track grid")
        total = getattr(track, "getNumGridPatterns" + axis)()
        patterns = [list(getattr(track, "getGridPattern" + axis)(i)) for i in range(total)]
        require(len(patterns) == 1 and patterns[0][0] == origin
                and patterns[0][2] == pitch and patterns[0][1] > 0,
                "actual installed track grid mismatch")
        observed[layer_name + axis] = patterns
    return observed


def validate_vector(value, policy, instance, orientation, location):
    require(isinstance(value, dict) and set(value) in ({"schemaVersion", "instances", "count", "phase", "globalGridNm", "nativeAccessSha256"}, {"schemaVersion", "instances", "count", "phase", "globalGridNm", "nativeAccessSha256", "fixtureDefSha256"}), "vector keys mismatch")
    require(isinstance(value, dict)
            and value.get("schemaVersion") == "acg.router-access-vector.v2",
            "unsupported router vector")
    for key in ("count", "phase"):
        require(type(value.get(key)) is int and value[key] == policy[key],
                "vector " + key + " mismatch")
    require(value.get("globalGridNm") == policy["globalGridNm"], "vector grid mismatch")
    require(value.get("nativeAccessSha256") == policy["nativeAccessSha256"], "vector native sidecar hash mismatch")
    declared = value.get("instances", {}).get(instance)
    require(isinstance(declared, dict) and set(declared) == {"orientation", "bboxLocationNm"} and declared.get("orientation") == orientation
            and declared.get("bboxLocationNm") == location,
            "vector instance transform mismatch")


class VerifiedInputs:
    """One immutable planning snapshot, rehashed before any published output."""
    def __init__(self):
        self.contents = {}
        self.hashes = {}
        self.json_values = {}
        self.profiles = {}

    def read(self, path):
        require(path is not None, "trusted input path missing")
        key = str(Path(path).absolute())
        if key not in self.contents:
            data = Path(key).read_bytes()
            self.contents[key] = data
            self.hashes[key] = hashlib.sha256(data).hexdigest()
        return self.contents[key]

    def hash(self, path):
        self.read(path)
        return self.hashes[str(Path(path).absolute())]

    def text(self, path):
        return self.read(path).decode().replace("\r\n", "\n").replace("\r", "\n")

    def json(self, path):
        key = str(Path(path).absolute())
        if key not in self.json_values:
            self.json_values[key] = json.loads(self.text(path))
        return self.json_values[key]

    def profile(self, path):
        key = str(Path(path).absolute())
        if key not in self.profiles:
            value = self.json(path)
            validate_profile_value(value, self.hash)
            self.profiles[key] = value
        return self.profiles[key]

    def revalidate(self):
        for path, expected in self.hashes.items():
            require(Path(path).is_file() and digest(path) == expected,
                    "trusted input changed before output: " + path)


def master_key(master):
    return (master.getLib().getId(), master.getName())


def mpin_key(mpin):
    return (mpin.getMTerm().getMaster().getLib().getId(), mpin.getId())


def index_actual_access_points(aps):
    indexed = {}
    for obj in aps:
        mpin = obj.getMPin()
        if mpin is not None:
            record = ap_record(obj)
            indexed.setdefault(mpin_key(mpin), {}).setdefault(
                signature(record), []).append((obj, record))
    return indexed


def active_index(records):
    indexed = {}
    for record in records:
        indexed.setdefault((record["instance"], record["pin"]), []).append(record)
    return indexed


def validate_profile_value(value, hash_file):
    require(isinstance(value, dict)
            and value.get("schemaVersion") == "acg.frozen-profile-inputs.v1"
            and isinstance(value.get("files"), list) and value["files"],
            "unsupported frozen profile bundle")
    paths = set()
    for item in value["files"]:
        require(isinstance(item, dict) and isinstance(item.get("snapshot"), str)
                and item["snapshot"] not in paths, "invalid profile snapshot")
        paths.add(item["snapshot"])
        require(Path(item["snapshot"]).is_file()
                and hash_file(item["snapshot"]) == item.get("sha256"),
                "profile snapshot hash mismatch")
    return value


def validate_profile(path):
    return validate_profile_value(json.loads(Path(path).read_text()), digest)


def validate_access_classes(plans):
    """OpenDB owns AP lists by (MPin, pattern index), not MPin alone."""
    # MPin IDs are scoped to a library. Include the owning library ID rather
    # than SWIG proxy identity so repeated native wrappers share one bucket.
    groups = {}
    for plan in plans:
        mpin = plan["mpin"]
        key = ((mpin.getMTerm().getMaster().getLib().getId(), mpin.getId())
               if hasattr(mpin, "getId") else mpin)
        classes, owners = groups.setdefault(key, ({}, {}))
        index = plan["activeIndex"]
        actual = {a["id"] for a in plan["actual"]}
        selected = {a["id"] for a in plan["selected"]}
        require(selected <= actual, "selected AP is outside active class")
        previous = classes.get(index)
        if previous is not None:
            require(actual == previous[0], "same active class has inconsistent native IDs")
            require(selected == previous[1], "shared access class needs conflicting selections")
        else:
            classes[index] = (actual, selected)
        for ap_id in actual:
            require(ap_id not in owners or owners[ap_id] == index,
                    "actual AP ID belongs to multiple patterns")
            owners[ap_id] = index


def validate_native_retention(before, after, removed):
    require(set(after) == set(before) - set(removed),
            "native AP IDs changed outside requested removals")
    require(all(after[key] == before[key] for key in after),
            "retained native AP geometry or directions changed")


def validate_filtered_active(plans, dump):
    records = active_index(parse_active_dump(dump))
    for plan in plans:
        actual = records.get((plan["instance"], plan["pin"]), [])
        require(len(actual) == len(plan["selected"])
                and {signature(r) for r in actual}
                == {signature(r) for r in plan["selected"]},
                "filtered active pattern differs from selected native APs")


def integer_list(value, size, name):
    require(isinstance(value, list) and len(value) == size
            and all(type(x) is int and abs(x) <= 10**9 for x in value), "invalid " + name)
    return value


def native_point(point, geometry, location, orientation, geometry_profile=GEOMETRY_PROFILE):
    """Transform native R0-local coordinates, never PA orientation-class points."""
    integer_list(point, 2, "native point")
    integer_list(location, 2, "instance location")
    require(geometry_profile in (GEOMETRY_PROFILE, SELECTED_SITE_PROFILE), "unsupported geometry profile")
    selected_site = geometry_profile == SELECTED_SITE_PROFILE
    require(geometry["origin"] == [0, 0] and type(geometry["height"]) is int
            and geometry["height"] == (2100 if selected_site else 2700),
            "unsupported master origin or height")
    require(orientation in (("R0",) if selected_site else ("R0", "MX")), "unsupported native orientation")
    return [location[0] + point[0], location[1] +
            (point[1] if orientation == "R0" else geometry["height"] - point[1])]


def native_box(box, geometry, location, orientation, geometry_profile=GEOMETRY_PROFILE):
    integer_list(box, 4, "native rectangle")
    a = native_point(box[:2], geometry, location, orientation, geometry_profile)
    b = native_point(box[2:], geometry, location, orientation, geometry_profile)
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])]


def rectangle_covered(box, metal):
    """Exact rectangle difference; bounding boxes cannot certify a pin window."""
    remaining = [box]
    for shape in metal:
        next_remaining = []
        for r in remaining:
            x0, y0, x1, y1 = max(r[0], shape[0]), max(r[1], shape[1]), min(r[2], shape[2]), min(r[3], shape[3])
            if x0 >= x1 or y0 >= y1:
                next_remaining.append(r)
                continue
            for part in ([r[0], r[1], x0, r[3]], [x1, r[1], r[2], r[3]],
                         [x0, r[1], x1, y0], [x0, y1, x1, r[3]]):
                if part[0] < part[2] and part[1] < part[3]:
                    next_remaining.append(part)
        remaining = next_remaining
    return not remaining


def validate_native_selection(value, policy, vector, geometry, profile, inputs):
    geometry_profile = policy["geometryProfile"]
    require(geometry_profile in (GEOMETRY_PROFILE, SELECTED_SITE_PROFILE), "unsupported geometry profile")
    selected_site = geometry_profile == SELECTED_SITE_PROFILE
    if selected_site:
        require(type(policy["count"]) is int and policy["count"] == 1
                and type(policy["phase"]) is int and policy["phase"] == 0,
                "unsupported selected-site count/phase")
    require(isinstance(value, dict) and value.get("schemaVersion") == "acg.sky130.access-selection.v1"
            and value.get("qualification") == "experimental-screening-only"
            and value.get("orientation") == "R0" and value.get("witnessUnits") == "nm"
            and value.get("dbuPerNm") == 4 and type(value.get("dbuPerNm")) is int
            and value.get("gdsDbuUm") == "0.00025", "unsupported native sidecar geometry")
    integer_list(geometry["origin"], 2, "master origin")
    require(value.get("top") == geometry["name"] and geometry["origin"] == [0, 0]
            and type(geometry["height"]) is int and geometry["height"] == (2100 if selected_site else 2700)
            and type(geometry["width"]) is int and geometry["width"] > 0,
            "native top/master geometry mismatch")
    require(vector.get("schemaVersion") == "acg.router-access-vector.v2"
            and vector.get("nativeAccessSha256") == policy["nativeAccessSha256"],
            "native sidecar/vector binding mismatch")
    require(value.get("globalGridNm") == GRID and all(type(n) is int for n in value["globalGridNm"].values()) and value.get("count") == policy["count"]
            and type(value.get("count")) is int and value.get("phase") == policy["phase"]
            and type(value.get("phase")) is int, "native vector mismatch")
    origin = integer_list(value.get("rowOriginNm"), 2, "generation row origin")
    configs = [item for item in profile["files"] if Path(item.get("source", "")).name == "config.json"]
    require(len(configs) == 1, "one source-bound native config required")
    config = inputs.json(configs[0]["snapshot"])
    require(isinstance(config, dict) and config.get("tech") == "sky130" and type(config.get("track_num")) is int
            and config["track_num"] == (7 if selected_site else 9)
            and config.get("experimental_sky130_contact_plan") is True,
            "unsupported native config profile")
    if selected_site:
        require(config.get("experimental_sky130_local_fixed_plan") is True
                and value.get("shapeMode") == "selected-site-v1"
                and origin == [0, 0] and 0 < geometry["width"] <= 10**9,
                "unsupported selected-site fixed plan/mode/origin")
    access = config.get("experimental_sky130_access")
    require(isinstance(access, dict) and all(type(access.get(k)) is int for k in ("count", "phase", "rowXNm", "rowYNm")), "invalid native access config types")
    expected_access = {"count": policy["count"], "phase": policy["phase"],
                       "rowXNm": origin[0], "rowYNm": origin[1], "orientation": "R0"}
    if selected_site:
        expected_access["shapeMode"] = "selected-site-v1"
    require(access == expected_access,
            "native config/sidecar access mismatch")
    pins = set(policy["signalPins"])
    counts = value.get("validatedSelectedCounts")
    require(isinstance(counts, dict) and set(counts) == pins and all(type(n) is int
            and n >= policy["count"] for n in counts.values()), "invalid native potential counts")
    windows = value.get("windows")
    require(isinstance(windows, list) and len(windows) == len(pins) * policy["count"],
            "native selected window cardinality mismatch")
    result = {pin: [] for pin in pins}
    centers = set()
    for w in windows:
        require(isinstance(w, dict) and set(w) == {"net", "centerNm", "m1LandingNm", "futureVia1Nm",
                "futureM2LandingNm", "globalYIndex"} and isinstance(w["net"], str) and w["net"] in pins, "invalid native window")
        x, y = integer_list(w["centerNm"], 2, "selected center")
        require((x, y) not in centers, "duplicate native selected center")
        centers.add((x, y))
        expected = {"m1LandingNm": [x-160, y-130, x+160, y+130],
                    "futureVia1Nm": [x-75, y-75, x+75, y+75],
                    "futureM2LandingNm": [x-130, y-160, x+130, y+160]}
        for key, rectangle in expected.items():
            integer_list(w[key], 4, key)
            require(w[key] == rectangle and all(n % 5 == 0 for n in rectangle)
                    and 0 <= rectangle[0] < rectangle[2] <= geometry["width"]
                    and 0 <= rectangle[1] < rectangle[3] <= geometry["height"],
                    "unsupported native landing geometry")
        gx, gy = x + origin[0], y + origin[1]
        ky = (gy - GRID["yOrigin"]) // GRID["yPitch"]
        require((gx-GRID["xOrigin"]) % GRID["xPitch"] == 0
                and (gy-GRID["yOrigin"]) % GRID["yPitch"] == 0
                and type(w["globalYIndex"]) is int and w["globalYIndex"] == ky
                and ky % 2 == policy["phase"], "native generation grid/phase mismatch")
        pin = geometry["pins"].get(w["net"])
        require(pin is not None and pin["signal"] == "SIGNAL", "native window pin missing")
        metal = [box for port in pin["ports"] for layer, box in port if layer == "met1"]
        require(rectangle_covered(w["m1LandingNm"], metal), "native window not covered by same-pin M1")
        result[w["net"]].append(w)
    require(all(len(ws) == policy["count"] for ws in result.values()), "native per-pin count mismatch")
    if selected_site:
        validate_selected_site_metal(value, result, geometry)
    return result


def validate_selected_site_metal(value, windows, geometry):
    """Validate declared emitted metal, without inferring connectivity or PV."""
    expected = sorted((pin, tuple(w["m1LandingNm"]))
                      for pin, ws in windows.items() for w in ws)
    actual_envelopes = []
    for field in ("nativeM1Envelopes", "nativeM1Connectors"):
        entries = value.get(field)
        require(isinstance(entries, list), "missing selected-site " + field)
        for entry in entries:
            require(isinstance(entry, dict) and set(entry) == {"net", "rectNm"}
                    and isinstance(entry["net"], str) and entry["net"] in windows,
                    "invalid selected-site metal entry")
            box = integer_list(entry["rectNm"], 4, "selected-site metal rectangle")
            require(all(n % 5 == 0 for n in box)
                    and 0 <= box[0] < box[2] <= geometry["width"]
                    and 0 <= box[1] < box[3] <= geometry["height"],
                    "invalid selected-site metal bounds")
            pin = geometry["pins"][entry["net"]]
            metal = [r for port in pin["ports"] for layer, r in port if layer == "met1"]
            require(rectangle_covered(box, metal), "selected-site metal not covered by same-pin M1")
            if field == "nativeM1Envelopes":
                actual_envelopes.append((entry["net"], tuple(box)))
    require(sorted(actual_envelopes) == expected,
            "selected-site envelopes differ from selected windows")


def choose_native(records, policy, windows, geometry, location, orientation):
    _, eligible = choose(records, policy["count"], policy["phase"])
    chosen, matches = [], []
    for w in sorted(windows, key=lambda w: (w["centerNm"][1], w["centerNm"][0])):
        center = native_point(w["centerNm"], geometry, location, orientation, policy["geometryProfile"])
        box = native_box(w["m1LandingNm"], geometry, location, orientation, policy["geometryProfile"])
        gx, gy = center
        require((gx-GRID["xOrigin"]) % GRID["xPitch"] == 0
                and (gy-GRID["yOrigin"]) % GRID["yPitch"] == 0
                and ((gy-GRID["yOrigin"]) // GRID["yPitch"]) % 2 == policy["phase"],
                "transformed native center grid/phase mismatch")
        found = [a for a in eligible if a["globalNm"] == center]
        require(len(found) == 1, "selected native center missing or ambiguous in actual pin APs")
        require(box[0] < gx < box[2] and box[1] < gy < box[3], "actual AP outside native window")
        chosen.append(found[0])
        matches.append({"nativeLocalCenterNm": w["centerNm"], "nativeGlobalCenterNm": center,
                        "nativeLocalM1WindowNm": w["m1LandingNm"], "nativeGlobalM1WindowNm": box,
                        "nativeGlobalVia1Nm": native_box(w["futureVia1Nm"], geometry, location, orientation, policy["geometryProfile"]),
                        "nativeGlobalM2LandingNm": native_box(w["futureM2LandingNm"], geometry, location, orientation, policy["geometryProfile"]),
                        "actualAccessPointId": found[0]["id"]})
    require(len(chosen) == policy["count"] and len({a["id"] for a in chosen}) == len(chosen),
            "selected native AP count mismatch")
    return chosen, eligible, matches


def master_provenance(provenance, master_name):
    """Select only this actual master's proof; never borrow another master's proof."""
    keys = {"gds", "profile", "vector", "nativeAccess"}
    require(isinstance(provenance, dict), "invalid provenance")
    if set(provenance) == keys:
        return provenance
    require(master_name in provenance and isinstance(provenance[master_name], dict)
            and set(provenance[master_name]) == keys,
            "missing per-master native-access provenance: " + master_name)
    return provenance[master_name]


def make_plan(odb, block, dump, provenance, lef_policies, unannotated_hash, inputs=None):
    inputs = inputs if inputs is not None else VerifiedInputs()
    plans, geometry, policies = [], {}, {}
    active = active_index(parse_active_dump(dump))
    actual_by_pin = index_actual_access_points(block.getAccessPoints())
    instances = list(block.getInsts())
    masters, master_instances = {}, {}
    for inst in instances:
        master = inst.getMaster()
        key = master_key(master)
        master_instances.setdefault(key, []).append(inst)
        if key in masters:
            continue
        raw = property_value(odb, master, MACRO_PROPERTY)
        declared = lef_policies.get(master.getName(), {"raw": None, "pins": {}})
        require(raw == declared["raw"], "LEF/imported macro policy mismatch")
        require(raw is not None or not declared["pins"], "pin policy without macro policy")
        if raw is None:
            masters[key] = None
            continue
        policy = decode_policy(raw)
        require(policy["unannotatedLefSha256"] == unannotated_hash, "unannotated LEF hash mismatch")
        require(set(declared["pins"]) == set(policy["signalPins"])
                and all(v == "signal" for v in declared["pins"].values()), "LEF PIN policy mismatch")
        tagged = [t for t in master.getMTerms() if t.getName() in declared["pins"]]
        require({t.getName() for t in tagged} == {t.getName() for t in master.getMTerms()
                if str(t.getSigType()) == "SIGNAL"} == set(policy["signalPins"]),
                "all signal pins require explicit policy")
        geom = master_geometry(master)
        require(canonical_hash(geom) == policy["masterGeometrySha256"],
                "master geometry hash mismatch")
        geometry[master.getName()] = geom
        selected_provenance = master_provenance(provenance, master.getName())
        for name, path in selected_provenance.items():
            require(path is not None and inputs.hash(path) == policy[name + "Sha256"],
                    name + " provenance mismatch")
        inputs.profile(selected_provenance["profile"])
        vector = inputs.json(selected_provenance["vector"])
        native = inputs.json(selected_provenance["nativeAccess"])
        native_windows = validate_native_selection(native, policy, vector, geom, inputs.profile(selected_provenance["profile"]), inputs)
        policies[master.getName()] = policy
        pins = []
        for term in tagged:
            require(str(term.getSigType()) == "SIGNAL", "unsupported pin policy")
            mpins = list(term.getMPins())
            require(len(mpins) == 1, "multiple MPins are not yet supported")
            mpin = mpins[0]
            pins.append((term.getName(), mpin, tuple(rectangle(mpin.getBBox())[:2]),
                         actual_by_pin.get(mpin_key(mpin), {})))
        masters[key] = (policy, vector, pins, native_windows)
    for inst in instances:
        master = inst.getMaster()
        cached = masters[master_key(master)]
        if cached is None:
            continue
        policy, vector, pins, native_windows = cached
        require(inst.getPinAccessIdx() >= 0, "unavailable active access pattern")
        orientation = str(inst.getOrient())
        require(orientation in ("R0", "MX"), "unsupported orientation")
        location = list(inst.getLocation())
        validate_vector(vector, policy, inst.getName(), orientation, location)
        for pin_name, mpin, bbox, candidates in pins:
            iterm = inst.findITerm(pin_name)
            require(iterm is not None and iterm.getNet() is not None,
                    "selected pin is unconnected")
            records, objects = [], {}
            for item in active.get((inst.getName(), pin_name), []):
                require(item["bbox"] == bbox, "ambiguous MPin bucket")
                matches = candidates.get(signature(item), [])
                require(len(matches) == 1, "ambiguous or unavailable active AP mapping")
                obj, cached_record = matches[0]
                record = dict(cached_record, lowType=item["lowType"], highType=item["highType"])
                record["globalNm"] = global_point(record["point"], location, orientation)
                records.append(record)
                objects[obj.getId()] = obj
            require(records, "unavailable active access pattern")
            chosen, eligible, matched = choose_native(records, policy, native_windows[pin_name], geometry[master.getName()], location, orientation)
            plans.append({"instance": inst.getName(), "pin": pin_name,
                          "master": master.getName(), "orientation": orientation,
                          "bboxLocationNm": location, "activeIndex": inst.getPinAccessIdx(),
                          "iterm": iterm, "mpin": mpin, "objects": objects,
                          "actual": records, "eligible": eligible, "selected": chosen, "nativeMatches": matched})
    validate_access_classes(plans)
    planned = {(p["instance"], p["pin"]) for p in plans}
    for key, cached in masters.items():
        if cached is not None:
            for inst in master_instances[key]:
                for pin_name, *_ in cached[2]:
                    require((inst.getName(), pin_name) in planned,
                            "shared class has unplanned consumer")
    return plans, geometry, policies


def validate_explicit_request(has_v2_policy, has_v1_policy, native_access):
    require(not has_v1_policy, "legacy/mixed V1 metadata unsupported by explicit V2 consumer")
    if native_access is not None:
        require(has_v2_policy, "explicit native-access request requires V2 annotation")
    if has_v2_policy:
        require(native_access is not None, "V2 policy requires native sidecar input")


def select_actual_provenance(provenance, names, lef_policies):
    require(isinstance(provenance, dict), "invalid per-master request")
    selected = set(names).intersection(provenance)
    for name in selected:
        master_provenance(provenance, name)
        require(lef_policies.get(name, {}).get("raw") is not None,
                "selected master missing V2 annotation: " + name)
    return selected


def run_filter(input_path, output_path, report_path, gds=None, profile=None, vector=None, lef=None, native_access=None, *, provenance_by_master=None):
    import odb
    src, dst, report = map(Path, (input_path, output_path, report_path))
    require(src.is_file(), "input ODB missing")
    require(src.resolve() != dst.resolve(), "input/output path collision")
    require(not dst.exists() and not report.exists(), "refusing to overwrite evidence")
    require(dst.resolve() != report.resolve(), "output/report path collision")
    inputs = VerifiedInputs()
    input_sha = inputs.hash(src)
    db = odb.dbDatabase.create()
    odb.read_db(db, str(src))
    block = db.getChip().getBlock()
    require(block is not None, "ODB has no block")
    lef_text = inputs.text(lef) if lef is not None else None
    lef_policies = parse_lef_policies(lef_text) if lef_text is not None else {}
    has_lef_policy = lef_text is not None and (MACRO_PROPERTY in lef_text or PIN_PROPERTY in lef_text)
    unique_masters = {master_key(i.getMaster()): i.getMaster() for i in block.getInsts()}
    has_policy = has_lef_policy or any(property_value(odb, master, MACRO_PROPERTY) is not None
                     or any(property_value(odb, t, PIN_PROPERTY) is not None
                            for t in master.getMTerms()) for master in unique_masters.values())
    has_v1 = (lef_text is not None and ("ACG_ROUTER_ACCESS_V1" in lef_text or "ACG_ROUTER_PIN_V1" in lef_text)) or any(
        property_value(odb, master, "ACG_ROUTER_ACCESS_V1") is not None
        or any(property_value(odb, term, "ACG_ROUTER_PIN_V1") is not None for term in master.getMTerms())
        for master in unique_masters.values())
    if provenance_by_master is None:
        validate_explicit_request(has_policy, has_v1, native_access)
        provenance = {"gds": gds, "profile": profile, "vector": vector, "nativeAccess": native_access}
    else:
        require(not has_v1 and isinstance(provenance_by_master, dict), "invalid per-master request")
        require(all(x is None for x in (gds, profile, vector, native_access)), "mixed provenance modes")
        actual_names = {master.getName() for master in unique_masters.values()}
        selected_names = select_actual_provenance(provenance_by_master, actual_names, lef_policies)
        actual_tagged = {master.getName() for master in unique_masters.values()
                         if property_value(odb, master, MACRO_PROPERTY) is not None
                         or lef_policies.get(master.getName(), {}).get("raw") is not None}
        require(actual_tagged == selected_names, "tagged masters missing per-master evidence")
        has_policy = bool(actual_tagged)
        provenance = provenance_by_master
    evidence = {"schemaVersion": "acg.router-access-filter.v2",
                "inputSha256": input_sha, "createdAccessPoints": 0,
                "completeFlowQualified": False, "physicalMaximumClaimed": False,
                "nativeProfilePolicyMeaning": "exact transformed generator-selected centers; no full-pin fallback",
                "annotationTrustBoundary": "external hash-bound sidecar/GDS/profile/vector contract; not intrinsic producer attestation or qualification"}
    if not has_policy:
        inputs.revalidate()
        shutil.copyfile(src, dst)
        evidence.update(mode="reference_untouched", outputSha256=digest(dst))
        require(evidence["inputSha256"] == evidence["outputSha256"], "copy changed bytes")
    else:
        require(block.getDbUnitsPerMicron() == 1000, "only 1000 DBU/um supported")
        require(lef is not None and Path(lef).is_file(), "exact source LEF required")
        unannotated_hash = hashlib.sha256(unannotated_lef(lef_text).encode()).hexdigest()
        tracks = validate_tracks(block, db.getTech())
        with tempfile.TemporaryDirectory(prefix="router-active-pattern-") as tmp:
            path = Path(tmp) / "active.txt"
            odb.dumpAPs(block, str(path))
            dump = path.read_text()
        plans, before, policies = make_plan(odb, block, dump,
                                           provenance, lef_policies, unannotated_hash, inputs)
        require(plans, "no policy plans")
        native_before = {a.getId(): ap_record(a) for a in block.getAccessPoints()}
        active_ids = {a["id"] for p in plans for a in p["actual"]}
        keep = {a["id"] for p in plans for a in p["selected"]}
        remove = {a["id"]: a for p in plans for a in p["actual"] if a["id"] not in keep}
        # Clear every reference to any soon-to-be-removed AP, including stale refs.
        preferences = []
        planned_terms = {(p["instance"], p["pin"]) for p in plans}
        objects_by_id = {aid: obj for p in plans for aid, obj in p["objects"].items()}
        for inst in block.getInsts():
            for iterm in inst.getITerms():
                refs = list(iterm.getPrefAccessPoints())
                if any(a.getId() in remove for a in refs) or (inst.getName(), iterm.getMTerm().getName()) in planned_terms:
                    preferences.append((iterm, [a for a in refs if a.getId() not in remove]))
        for term, refs in preferences:
            term.clearPrefAccessPoints()
            for ap in refs:
                term.setAccessPoint(ap.getMPin(), ap)
        for aid in remove:
            obj = objects_by_id[aid]
            odb.dbAccessPoint.destroy(obj)
        for plan in plans:
            plan["iterm"].clearPrefAccessPoints()
            ap = plan["objects"][plan["selected"][0]["id"]]
            plan["iterm"].setAccessPoint(plan["mpin"], ap)
        representatives = {p["master"]: p["instance"] for p in plans}
        after = {name: master_geometry(block.findInst(representatives[name]).getMaster())
                 for name in before}
        require(before == after, "master geometry changed")
        native_after = {a.getId(): ap_record(a) for a in block.getAccessPoints()}
        validate_native_retention(native_before, native_after, remove)
        with tempfile.TemporaryDirectory(prefix="router-filtered-pattern-") as tmp:
            path = Path(tmp) / "active.txt"
            odb.dumpAPs(block, str(path))
            filtered_dump = path.read_text()
        validate_filtered_active(plans, filtered_dump)
        for plan in plans:
            require(block.findInst(plan["instance"]).getPinAccessIdx() == plan["activeIndex"],
                    "instance active pattern index changed")
            require([a.getId() for a in plan["iterm"].getPrefAccessPoints()]
                    == [plan["selected"][0]["id"]], "instance preferred AP mismatch")
        records = [{k: v for k, v in p.items()
                    if k not in ("objects", "mpin", "iterm")} for p in plans]
        evidence.update(mode="treatment", policies=policies, tracks=tracks, records=records,
                        sourceLefSha256=inputs.hash(lef), pinPolicySource="parsed exact LEF; OpenDB drops custom PIN props",
                        removedIds=sorted(remove), activePatternDump=dump,
                        postFilterActivePatternDump=filtered_dump,
                        untouchedPatternAccessPointIds=sorted(set(native_before) - active_ids),
                        allRetainedNativeAccessPointsUnchanged=True,
                        perPatternAndInstancePreferencesValidated=True,
                        masterGeometrySha256={k: canonical_hash(v) for k, v in before.items()},
                        fullMasterGeometryPreserved=True,
                        nextProcess="read_db filtered.odb; detailed_route -no_pin_access",
                        scope="actual retained met1 UP router APs; no physical access maximum")
        # All policy validation precedes database mutation; no output until all checks pass.
        with tempfile.NamedTemporaryFile(prefix=dst.name + ".", dir=dst.parent,
                                         delete=False) as handle:
            temp = Path(handle.name)
        try:
            odb.write_db(db, str(temp))
            inputs.revalidate()
            os.replace(temp, dst)
        finally:
            if temp.exists():
                temp.unlink()
        evidence["outputSha256"] = digest(dst)
    report.write_text(json.dumps(evidence, indent=2) + "\n")
    try:
        inputs.revalidate()  # Also detect changed trusted files after publication.
    except BaseException:
        dst.unlink(missing_ok=True)
        report.unlink(missing_ok=True)
        raise
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--report", required=True)
    for name in ("gds", "profile", "vector", "lef", "native-access"):
        parser.add_argument("--" + name)
    raw = os.environ.get("ROUTER_ACCESS_ARGS")
    args = parser.parse_args(json.loads(raw) if raw else None)
    result = run_filter(args.input, args.output, args.report, args.gds, args.profile, args.vector, args.lef, args.native_access)
    print(json.dumps({"mode": result["mode"], "outputSha256": result["outputSha256"]}))


if __name__ == "__main__":
    main()
