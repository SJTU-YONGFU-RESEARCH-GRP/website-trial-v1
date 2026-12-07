"""Run under OpenROAD -python with M02_ACCESS_RECEIPT and M02_CANDIDATE_OUTPUT."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

import odb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from router_access_policy import parse_active_dump


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def selected_blocks(path, targets):
    blocks = {}
    current = None
    with path.open() as stream:
        for line in stream:
            if line.startswith("Inst: "):
                name = line[6:].rstrip()
                current = None
                if name in targets:
                    if name in blocks:
                        raise ValueError(f"duplicate instance in native dump: {name}")
                    current = blocks[name] = []
            if current is not None:
                current.append(line)
    if set(blocks) != targets:
        raise ValueError("native dump omitted a requested instance")
    return blocks


def read_bound_json(reference):
    path = Path(reference["path"])
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != reference["sha256"]:
        raise ValueError(f"receipt digest mismatch: {path}")
    return json.loads(raw)


def inspect(receipt, policy=None):
    raw = receipt.read_bytes()
    payload = json.loads(raw)
    provenance = {}
    if policy is None and "savedPinAccess" in payload:
        saved = payload["savedPinAccess"]
    else:
        if not policy or policy not in payload or "savedPinAccess" in payload:
            raise ValueError("select a recorded policy for a grouped access receipt")
        record = payload[policy]
        route = read_bound_json(record["route"])
        plan = read_bound_json(record["plan"])
        saved = record["access"]
        if (route["side"] != "research" or route["plan"] != record["plan"]
                or Path(record["plan"]["path"]).parent.name != policy
                or route["database"] != saved["database"]):
            raise ValueError("route, plan and access references do not match")
        source = plan["branches"]["research"]["database"]
        if digest(Path(source["path"])) != source["sha256"]:
            raise ValueError("source database digest mismatch")
        source_db = odb.dbDatabase.create()
        odb.read_db(source_db, source["path"])
        source_block = source_db.getChip().getBlock()
        before = {}
        for item in saved["missingExamples"]:
            inst = source_block.findInst(item["instance"])
            before[item["instance"]] = inst.getMaster().getName() if inst else None
        provenance = {"policy": policy, "route": record["route"], "plan": record["plan"],
                      "sourceDatabase": source, "sourceInstanceMasters": before}
        odb.dbDatabase.destroy(source_db)
    database = Path(saved["database"]["path"])
    if digest(database) != saved["database"]["sha256"]:
        raise ValueError("database differs from saved access receipt")
    db = odb.dbDatabase.create()
    odb.read_db(db, str(database))
    block = db.getChip().getBlock()
    examples = saved["missingExamples"]
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "active.txt"
        odb.dumpAPs(block, str(path))
        blocks = selected_blocks(path, {item["instance"] for item in examples})
    rows = []
    for item in examples:
        name, pin = item["instance"], item["pin"]
        inst = block.findInst(name)
        term = inst.findITerm(pin)
        if (inst.getMaster().getName() != item["master"] or
                term.getNet().getName() != item["net"] or term.getPrefAccessPoints()):
            raise ValueError(f"missing pin identity or state differs: {name}/{pin}")
        lines = blocks[name]
        if f"  iterm: {pin}\n" not in lines:
            raise ValueError(f"native dump omitted pin: {name}/{pin}")
        points = parse_active_dump("".join(lines))
        rows.append({**item, "activeIndex": inst.getPinAccessIdx(),
                     "orientation": str(inst.getOrient()), "activePattern": "".join(lines),
                     "candidateCount": sum(point["pin"] == pin for point in points)})
    return {**provenance, "sourceReceipt": str(receipt), "sourceReceiptSha256": hashlib.sha256(raw).hexdigest(),
            "database": saved["database"], "totalMissing": saved["missingAccess"],
            "inspectedExamples": rows}


if __name__ == "__main__":
    result = inspect(Path(os.environ["M02_ACCESS_RECEIPT"]), os.getenv("M02_ACCESS_POLICY"))
    Path(os.environ["M02_CANDIDATE_OUTPUT"]).write_text(json.dumps(result, indent=2) + "\n")
