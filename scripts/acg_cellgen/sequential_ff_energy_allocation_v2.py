"""Diagnostic normal-operation FF allocation; no measured zero or flow authority."""
import math


def allocate(kind, events, energies, *, active_level=0):
    """Partition the exact 16 inactive-control events at one frozen coordinate.

    A capture energy belongs to Q. Its complementary input-table rise entry
    is an explicit allocation zero, retaining the capture identity as evidence.
    """
    if kind not in ("rising_reset_dff", "rising_set_dff"):
        raise ValueError("expected typed rising FF")
    if type(active_level) is not int or active_level not in (0, 1):
        raise ValueError("invalid control polarity")
    control = "R" if kind == "rising_reset_dff" else "S"
    inactive = 1 - active_level
    expected = {}
    for d in (0, 1):
        for c in (0, 1):
            for q in (0, 1):
                for role in ("D", "C"):
                    before = dict(D=d, C=c, Q=q, **{control: inactive})
                    after = dict(before)
                    after[role] = 1 - before[role]
                    if role == "C" and c == 0:
                        after["Q"] = d
                    key = (role, tuple(sorted(before.items())))
                    expected[key] = (before, after)
    seen = {}; ids = set()
    for event in events:
        role = event.get("input"); before = event.get("before", {})
        after = event.get("after", {}); eid = event.get("id")
        if (set(before) != {"D", "C", "Q", control} or set(after) != set(before)
                or any(type(v) is not int or v not in (0, 1)
                       for v in (*before.values(), *after.values()))):
            raise ValueError("invalid typed state")
        key = (role, tuple(sorted(before.items())))
        if key not in expected or after != expected[key][1]:
            raise ValueError("not a legal inactive-control event")
        if not isinstance(eid, str) or not eid or eid in ids or key in seen:
            raise ValueError("duplicate or missing event identity")
        if type(event.get("outputToggle")) is not bool or event["outputToggle"] != (before["Q"] != after["Q"]):
            raise ValueError("incorrect output-toggle declaration")
        ids.add(eid); seen[key] = event
    if set(seen) != set(expected) or set(energies) != ids:
        raise ValueError("complete exact 16-event measurement inventory required")
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in energies.values()):
        raise ValueError("missing or nonfinite signed measured energy")
    groups = {}; ledger = []
    for event in seen.values():
        role = event["input"]; before = event["before"]; after = event["after"]
        eid = event["id"]; value = energies[eid]
        toggle = event["outputToggle"]
        held = tuple(sorted((k, v) for k, v in before.items() if k != role))
        if toggle:
            group = ("output", "C", ((control, inactive),))
            edge = "rise" if after["Q"] else "fall"
        else:
            group = ("input", role, held)
            edge = "rise" if after[role] else "fall"
        entry = dict(valueJ=value, measuredEventId=eid, allocation="measured-event")
        if edge in groups.setdefault(group, {}):
            raise ValueError("ambiguous measured allocation")
        groups[group][edge] = entry
        ledger.append(dict(eventId=eid, group=group, edge=edge, valueJ=value))
        if toggle:
            complementary = ("input", "C", held)
            bucket = groups.setdefault(complementary, {})
            if "rise" in bucket:
                raise ValueError("duplicate capture complement")
            bucket["rise"] = dict(valueJ=0.0, measuredEventId=eid,
                allocation="zero-because-measured-event-owned-by-Q")
    if any(set(edges) != {"rise", "fall"} for edges in groups.values()):
        raise ValueError("unpaired allocated table")
    return dict(schema="acg.ff-energy-allocation.v2", kind=kind,
        controlInactiveLevel=inactive, groups=groups, ledger=ledger,
        scope="conditional synthetic accounting; no activity-correlation proof",
        eligibleForFlow=False)


def analytical_power(allocation, clock_density_hz, data_density_hz, probabilities):
    """Independent event-rate sum, with caller-declared per-event probabilities.

    Probabilities are conditional on an input edge, not inferred physical state
    occupancy. Output switching energy is separate from this signed internal sum.
    """
    ledger = allocation["ledger"]
    if set(probabilities) != {x["eventId"] for x in ledger}:
        raise ValueError("exact event probability inventory required")
    for value in (clock_density_hz, data_density_hz, *probabilities.values()):
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("invalid declared activity")
    if any(v > 1 for v in probabilities.values()):
        raise ValueError("probability exceeds one")
    for role in ("C", "D"):
        total = math.fsum(probabilities[x["eventId"]] for x in ledger if x["group"][1] == role)
        if not math.isclose(total, 1.0, rel_tol=0.0, abs_tol=8 * math.ulp(1.0)):
            raise ValueError("per-input edge probabilities must sum to one")
    return math.fsum(x["valueJ"] * probabilities[x["eventId"]] *
        (clock_density_hz if x["group"][1] == "C" else data_density_hz)
        for x in ledger)
