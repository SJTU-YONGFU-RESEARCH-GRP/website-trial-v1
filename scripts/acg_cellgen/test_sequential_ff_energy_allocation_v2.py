import copy
import math
import pytest
from sequential_ff_energy_allocation_v2 import allocate, analytical_power


def fixture(kind="rising_reset_dff", active=0):
    control = "R" if kind == "rising_reset_dff" else "S"
    events = []
    for d in (0, 1):
        for c in (0, 1):
            for q in (0, 1):
                for role in ("D", "C"):
                    before = dict(D=d, C=c, Q=q, **{control: 1-active})
                    after = dict(before); after[role] ^= 1
                    if role == "C" and c == 0: after["Q"] = d
                    events.append(dict(id=f"{role}-{d}{c}{q}", input=role,
                        before=before, after=after, outputToggle=q != after["Q"]))
    energies = {e["id"]: (i-8)*1e-12 for i,e in enumerate(events)}
    return events, energies


@pytest.mark.parametrize("kind", ["rising_reset_dff", "rising_set_dff"])
@pytest.mark.parametrize("active", [0,1])
def test_exact_event_once_and_only_two_allocation_zeros(kind, active):
    events, energies = fixture(kind, active)
    result = allocate(kind, events, energies, active_level=active)
    assert len(result["ledger"]) == 16 and len(result["groups"]) == 9
    assert {x["eventId"] for x in result["ledger"]} == set(energies)
    assert math.fsum(x["valueJ"] for x in result["ledger"]) == math.fsum(energies.values())
    zeros = [x for edges in result["groups"].values() for x in edges.values()
             if x["allocation"].startswith("zero-")]
    assert len(zeros) == 2 and all(x["valueJ"] == 0 for x in zeros)
    captures = {e["id"] for e in events if e["outputToggle"]}
    assert {x["measuredEventId"] for x in zeros} == captures
    assert result["eligibleForFlow"] is False


def test_declared_asymmetric_activity_sum_not_zero_filling():
    events, energies = fixture(); result = allocate("rising_reset_dff", events, energies)
    # Explicit independent D=.3, C=.7, Q=.2 probabilities before each edge.
    def probability(e):
        p = {"D":.3,"C":.7,"Q":.2}
        return math.prod(p[k] if v else 1-p[k] for k,v in e["before"].items() if k in p)
    probabilities = {e["id"]: probability(e) for e in events}
    expected = math.fsum(energies[e["id"]]*probability(e)*
        (2e6 if e["input"] == "C" else 1e6) for e in events)
    assert analytical_power(result,2e6,1e6,probabilities) == pytest.approx(expected,rel=1e-15)
    measured = {x["measuredEventId"] for g in result["groups"].values()
                for x in g.values() if x["allocation"] == "measured-event"}
    assert measured == set(energies)


@pytest.mark.parametrize("mutation", ["omit","extra","wrong_q","polarity","nan","duplicate"])
def test_incomplete_or_false_measurements_rejected(mutation):
    events, energies = fixture()
    if mutation == "omit": events.pop()
    elif mutation == "extra": energies["missing"] = 0
    elif mutation == "wrong_q": events[0]["after"]["Q"] ^= 1
    elif mutation == "polarity": events[0]["before"]["R"] = 0
    elif mutation == "nan": energies[events[0]["id"]] = float("nan")
    else: events[-1]["id"] = events[0]["id"]
    with pytest.raises(ValueError): allocate("rising_reset_dff",events,energies)


def test_actual_contract_normal_inventory():
    from sequential_bridge_contract import power_events
    for kind in ("rising_reset_dff","rising_set_dff"):
        control = "R" if kind == "rising_reset_dff" else "S"
        events = [e for e in power_events(kind,0) if e["input"] in ("D","C")
                  and e["before"][control] == e["after"][control] == 1]
        assert len(events) == 16
        assert len(allocate(kind,events,{e["id"]: -1e-12 for e in events})["ledger"]) == 16


@pytest.mark.parametrize("bad", [-.1,1.1,float("nan")])
def test_invalid_activity_rejected(bad):
    events, energies = fixture(); result = allocate("rising_reset_dff",events,energies)
    p={e["id"]:.125 for e in events};p[events[0]["id"]]=bad
    with pytest.raises(ValueError): analytical_power(result,1e6,1e6,p)
