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

MACRO_PROPERTY = "ACG_ROUTER_ACCESS_V1"
PIN_PROPERTY = "ACG_ROUTER_PIN_V1"
SCHEMA = "acg.router-access-policy.v1"
GRID = {"xOrigin": 230, "xPitch": 460, "yOrigin": 170, "yPitch": 340}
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
    return "v1:" + base64.urlsafe_b64encode(json.dumps(
        value, sort_keys=True, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_policy(text):
    require(isinstance(text, str) and text.startswith("v1:"), "unsupported encoding")
    try:
        raw = text[3:]
        value = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4),
                                          altchars=b"-_", validate=True))
    except (ValueError, UnicodeError) as exc:
        raise PolicyError("invalid policy encoding") from exc
    keys = {"schemaVersion", "count", "phase", "globalGridNm", "gdsSha256",
            "profileSha256", "vectorSha256", "masterGeometrySha256", "signalPins", "unannotatedLefSha256"}
    require(isinstance(value, dict) and set(value) == keys, "policy keys mismatch")
    require(value["schemaVersion"] == SCHEMA, "unsupported policy schema")
    require(type(value["count"]) is int and value["count"] in (1, 2), "count must be 1 or 2")
    require(type(value["phase"]) is int and value["phase"] in (0, 1), "phase must be 0 or 1")
    require(value["globalGridNm"] == GRID and all(
        type(x) is int for x in value["globalGridNm"].values()), "locked grid mismatch")
    require(isinstance(value["signalPins"], list) and value["signalPins"]
            and all(isinstance(x, str) and re.fullmatch(r"[^\s;]+", x) for x in value["signalPins"])
            and value["signalPins"] == sorted(set(value["signalPins"])), "invalid signal pin names")
    for name in ("gdsSha256", "profileSha256", "vectorSha256", "masterGeometrySha256", "unannotatedLefSha256"):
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
            elif not re.fullmatch(r"(MACRO ACG_ROUTER_ACCESS_V1|PIN ACG_ROUTER_PIN_V1) STRING ;",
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
    require(isinstance(value, dict)
            and value.get("schemaVersion") == "acg.router-access-vector.v1",
            "unsupported router vector")
    for key in ("count", "phase"):
        require(type(value.get(key)) is int and value[key] == policy[key],
                "vector " + key + " mismatch")
    require(value.get("globalGridNm") == policy["globalGridNm"], "vector grid mismatch")
    declared = value.get("instances", {}).get(instance)
    require(isinstance(declared, dict) and declared.get("orientation") == orientation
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
        for name, path in provenance.items():
            require(path is not None and inputs.hash(path) == policy[name + "Sha256"],
                    name + " provenance mismatch")
        inputs.profile(provenance["profile"])
        vector = inputs.json(provenance["vector"])
        policies[master.getName()] = policy
        pins = []
        for term in tagged:
            require(str(term.getSigType()) == "SIGNAL", "unsupported pin policy")
            mpins = list(term.getMPins())
            require(len(mpins) == 1, "multiple MPins are not yet supported")
            mpin = mpins[0]
            pins.append((term.getName(), mpin, tuple(rectangle(mpin.getBBox())[:2]),
                         actual_by_pin.get(mpin_key(mpin), {})))
        masters[key] = (policy, vector, pins)
    for inst in instances:
        master = inst.getMaster()
        cached = masters[master_key(master)]
        if cached is None:
            continue
        policy, vector, pins = cached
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
            chosen, eligible = choose(records, policy["count"], policy["phase"])
            plans.append({"instance": inst.getName(), "pin": pin_name,
                          "master": master.getName(), "orientation": orientation,
                          "bboxLocationNm": location, "activeIndex": inst.getPinAccessIdx(),
                          "iterm": iterm, "mpin": mpin, "objects": objects,
                          "actual": records, "eligible": eligible, "selected": chosen})
    validate_access_classes(plans)
    planned = {(p["instance"], p["pin"]) for p in plans}
    for key, cached in masters.items():
        if cached is not None:
            for inst in master_instances[key]:
                for pin_name, *_ in cached[2]:
                    require((inst.getName(), pin_name) in planned,
                            "shared class has unplanned consumer")
    return plans, geometry, policies


def run_filter(input_path, output_path, report_path, gds=None, profile=None, vector=None, lef=None):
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
    evidence = {"schemaVersion": "acg.router-access-filter.v1",
                "inputSha256": input_sha, "createdAccessPoints": 0,
                "completeFlowQualified": False, "physicalMaximumClaimed": False,
                "nativeProfilePolicyMeaning": "frozen generation provenance only; requested router subset may differ",
                "annotationTrustBoundary": "external opt-in request, not native geometry qualification"}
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
                                           {"gds": gds, "profile": profile, "vector": vector}, lef_policies, unannotated_hash, inputs)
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
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--report", required=True)
    for name in ("gds", "profile", "vector", "lef"):
        parser.add_argument("--" + name)
    raw = os.environ.get("ROUTER_ACCESS_ARGS")
    args = parser.parse_args(json.loads(raw) if raw else None)
    result = run_filter(args.input, args.output, args.report, args.gds, args.profile, args.vector, args.lef)
    print(json.dumps({"mode": result["mode"], "outputSha256": result["outputSha256"]}))


if __name__ == "__main__":
    main()
