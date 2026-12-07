#!/usr/bin/env python3
"""Synthetic global-track policy tests; no native/GDS/DRC qualification implied."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from pin_access_policy import PROFILE, SCHEMA, box_at, connected_rectangles, covered, select_access_points


def fixture():
    points = [(690, 850), (1150, 850), (1610, 1190), (2070, 1190)]
    return {
        "schemaVersion": SCHEMA, "geometryProfile": PROFILE, "units": "nm",
        "pinAccessCount": 2, "pinOffsetPhase": 0,
        "row": {"originNm": [0, 0], "orientation": "R0", "widthNm": 4000, "heightNm": 2700},
        "globalGrid": {"originNm": [230, 170], "pitchNm": [460, 340]},
        "ports": {"A": "SIGNAL", "VDD": "POWER", "VSS": "GROUND", "VPB": "BODY"},
        "components": [{"id": "A:c0", "net": "A", "geometry": {"M1": [box_at(x, y, "M1") for x, y in points] + [[850, 800, 990, 820], [1280, 800, 1300, 1160], [1280, 1140, 1450, 1160], [1770, 1140, 1910, 1160]]}}],
        "candidates": [{"net": "A", "centerNm": list(p), "componentId": "A:c0"} for p in points],
        "obstacles": []}


def rejected(q):
    return [r["reason"] for r in select_access_points(q)["signals"]["A"]["rejectedCandidates"]]


class AccessPolicyTests(unittest.TestCase):
    def test_phase_zero_has_exact_global_track_witnesses(self):
        r = select_access_points(fixture()); a = r["signals"]["A"]
        self.assertEqual(r["status"], "available")
        self.assertEqual((a["selectedCount"], a["totalQualifiedPotentialCount"], a["phaseQualifiedPotentialCount"]), (2, 4, 2))
        self.assertEqual([w["centerNm"] for w in a["witnesses"]], [[690, 850], [1150, 850]])
        self.assertEqual([w["globalXTrackIndex"] for w in a["witnesses"]], [1, 2])
        self.assertTrue(all(w["globalYTrackIndex"] == 2 for w in a["witnesses"]))
        self.assertEqual(a["witnesses"][0]["landingWindowsNm"],
                         {"M1": [530, 720, 850, 980], "M2": [560, 690, 820, 1010], "VIA1": [615, 775, 765, 925]})
        self.assertFalse(r["productionBindingImplemented"])
        self.assertEqual(set(r["excludedPorts"]), {"VDD", "VSS", "VPB"})

    def test_phase_one_selects_actual_other_global_track(self):
        q = fixture(); q["pinOffsetPhase"] = 1
        a = select_access_points(q)["signals"]["A"]
        self.assertEqual([w["centerNm"] for w in a["witnesses"]], [[1610, 1190], [2070, 1190]])
        self.assertTrue(all(w["globalYTrackIndex"] == 3 for w in a["witnesses"]))

    def test_no_existing_m2_or_via_is_required(self):
        q = fixture()
        self.assertEqual(set(q["components"][0]["geometry"]), {"M1"})
        r = select_access_points(q)
        self.assertEqual(r["status"], "available")
        self.assertTrue(all(w["futureCutAndM2Only"] for w in r["signals"]["A"]["witnesses"]))
        self.assertFalse(r["existingViaReuseSupported"])

    def test_selected_count_is_not_pool_or_physical_maximum(self):
        q = fixture(); q["pinAccessCount"] = 1
        r = select_access_points(q); a = r["signals"]["A"]
        self.assertEqual((a["selectedCount"], a["totalQualifiedPotentialCount"]), (1, 4))
        self.assertIn("not maximum", r["countMeaning"])
        self.assertIn("completeness unproven", r["potentialCountScope"])

    def test_duplicate_center_does_not_supply_count_two(self):
        q = fixture(); q["candidates"] = [q["candidates"][0]] * 2
        a = select_access_points(q)["signals"]["A"]
        self.assertEqual((a["selectedCount"], a["totalQualifiedPotentialCount"]), (0, 1))
        self.assertEqual(a["rejectedCandidates"][0]["reason"], "DUPLICATE_PHYSICAL_ACCESS_CENTER")

    def test_metadata_cannot_replace_missing_m1(self):
        q = fixture(); q["components"][0]["geometry"]["M1"] = []
        q.update(qualified=True, selectedCount=2)
        self.assertEqual(set(rejected(q)), {"MISSING_CONNECTED_M1_LANDING_COVERAGE"})

    def test_m1_hole_not_covered_by_bounding_box(self):
        q = fixture(); q["candidates"] = q["candidates"][:1]; q["pinAccessCount"] = 1
        # A connected U with a gap through the middle of the requested landing.
        q["components"][0]["geometry"]["M1"] = [[530, 720, 650, 980], [660, 720, 850, 980], [530, 970, 850, 1000]]
        self.assertIn("MISSING_CONNECTED_M1_LANDING_COVERAGE", rejected(q))

    def test_wrong_net_and_component_are_unavailable(self):
        for mutation in ("net", "component"):
            q = fixture()
            if mutation == "net": q["components"][0]["net"] = "B"
            else: q["candidates"][0]["componentId"] = "missing"
            self.assertEqual(select_access_points(q)["status"], "unavailable")
            self.assertIn("WRONG_OR_MISSING_CONNECTED_NET_COMPONENT", rejected(q))

    def test_ambiguous_center_is_not_arbitrarily_assigned(self):
        q = fixture()
        q["candidates"].append(dict(q["candidates"][0], componentId="another"))
        self.assertIn("AMBIGUOUS_NET_OR_COMPONENT_AT_CENTER", rejected(q))
        self.assertEqual(select_access_points(q)["signals"]["A"]["selectedCount"], 0)

    def test_duplicate_or_disconnected_component_identity_rejected(self):
        q = fixture(); q["components"].append(copy.deepcopy(q["components"][0]))
        with self.assertRaisesRegex(ValueError, "unique"): select_access_points(q)
        q = fixture(); q["components"][0]["geometry"]["M1"].append([3000, 100, 3100, 200])
        with self.assertRaisesRegex(ValueError, "disconnected"): select_access_points(q)
        self.assertFalse(connected_rectangles([[0, 0, 5, 5], [5, 5, 10, 10]]))
        self.assertTrue(connected_rectangles([[0, 0, 5, 5], [5, 0, 10, 5]]))

    def test_fixed_grid_rejects_arbitrary_origin_pitch_and_local_phase(self):
        for field, value in (("originNm", [0, 0]), ("pitchNm", [460, 300]), ("pitchNm", [100, 340])):
            q = fixture(); q["globalGrid"][field] = value
            with self.assertRaisesRegex(ValueError, "installed global"): select_access_points(q)
        q = fixture(); q["row"]["localTrackPitchNm"] = 300
        with self.assertRaisesRegex(ValueError, "obsolete"): select_access_points(q)

    def test_off_grid_candidate_rejected_without_snapping(self):
        q = fixture(); q["candidates"][0]["centerNm"][0] += 1
        self.assertIn("OFF_INSTALLED_GLOBAL_TRACK_INTERSECTION", rejected(q))
        self.assertEqual(select_access_points(q)["status"], "unavailable")

    def test_phase_has_no_fallback(self):
        q = fixture(); q["candidates"] = q["candidates"][:2]; q["pinOffsetPhase"] = 1
        a = select_access_points(q)["signals"]["A"]
        self.assertEqual((a["selectedCount"], a["phaseQualifiedPotentialCount"]), (0, 0))

    def test_future_m2_other_net_obstacle_blocks(self):
        q = fixture(); q["obstacles"] = [{"net": "B", "layer": "M2", "rectNm": [810, 800, 830, 900]}]
        self.assertIn("BLOCKED_M2_LANDING_CLEARANCE", rejected(q))
        self.assertEqual(select_access_points(q)["status"], "unavailable")

    def test_existing_cut_blocks_even_same_net_exact_reuse(self):
        for net in ("A", "B"):
            q = fixture(); q["obstacles"] = [{"net": net, "layer": "VIA1", "rectNm": [615, 775, 765, 925]}]
            self.assertIn("EXISTING_CUT_CLEARANCE", rejected(q))
            self.assertEqual(select_access_points(q)["status"], "unavailable")

    def test_explicit_fixed_unknown_geometry_blocks(self):
        q = fixture(); q["obstacles"] = [{"net": None, "blocking": True, "layer": "M1", "rectNm": [850, 740, 900, 800]}]
        self.assertIn("BLOCKED_M1_LANDING_CLEARANCE", rejected(q))
        q["obstacles"][0]["blocking"] = False
        with self.assertRaisesRegex(ValueError, "explicit net"): select_access_points(q)

    def test_same_net_disconnected_or_unresolved_m1_is_obstacle(self):
        q = fixture()
        q["components"].append({"id": "A:c1", "net": "A", "geometry": {"M1": [[860, 740, 880, 800]]}})
        self.assertIn("BLOCKED_M1_LANDING_CLEARANCE", rejected(q))
        q = fixture(); q["obstacles"] = [{"net": "A", "layer": "M1", "rectNm": [860, 740, 880, 800]}]
        self.assertIn("BLOCKED_M1_LANDING_CLEARANCE", rejected(q))

    def test_rectangle_union_handles_seams_and_real_holes(self):
        self.assertTrue(covered([0, 0, 10, 10], [[0, 0, 5, 10], [5, 0, 10, 10]]))
        self.assertFalse(covered([0, 0, 10, 10], [[0, 0, 5, 10], [6, 0, 10, 10]]))
        self.assertFalse(covered([0, 0, 10, 10], [[0, 0, 10, 4], [0, 6, 10, 10]]))

    def test_row_boundary_applies_to_all_three_landing_rectangles(self):
        q = fixture(); q["row"]["heightNm"] = 1000
        self.assertIn("LANDING_OUTSIDE_ROW_BOUNDARY", rejected(q))
        self.assertEqual(select_access_points(q)["status"], "unavailable")

    def test_nonzero_row_origin_does_not_reset_global_phase(self):
        q = fixture(); q["row"]["originNm"] = [100, 200]
        w = select_access_points(q)["signals"]["A"]["witnesses"][0]
        self.assertEqual((w["centerNm"], w["rowLocalCenterNm"], w["globalYTrackIndex"]), ([690, 850], [590, 650], 2))
        self.assertEqual(q["globalGrid"]["originNm"], [230, 170])

    def test_fixed_grid_translation_by_340_flips_phase(self):
        q = fixture()
        for c in q["candidates"]: c["centerNm"][1] += 340
        for r in q["components"][0]["geometry"]["M1"]: r[1] += 340; r[3] += 340
        q["pinOffsetPhase"] = 1
        a = select_access_points(q)["signals"]["A"]
        self.assertEqual([w["centerNm"] for w in a["witnesses"]], [[690, 1190], [1150, 1190]])
        self.assertTrue(all(w["globalYTrackIndex"] == 3 for w in a["witnesses"]))
        q["candidates"][0]["centerNm"][1] -= 40
        self.assertIn("OFF_INSTALLED_GLOBAL_TRACK_INTERSECTION", rejected(q))

    def test_unsupported_orientation_and_missing_signal_unavailable(self):
        q = fixture(); q["row"]["orientation"] = "MX"
        self.assertEqual(select_access_points(q)["reason"], "UNSUPPORTED_ROW_ORIENTATION")
        q = fixture(); q["ports"]["Y"] = "SIGNAL"
        self.assertEqual(select_access_points(q)["status"], "unavailable")
        self.assertEqual(select_access_points(q)["signals"]["Y"]["selectedCount"], 0)

    def test_two_signal_component_geometry_is_automatically_screened(self):
        q = fixture(); q["pinAccessCount"] = 1; q["ports"]["Y"] = "SIGNAL"
        q["components"].append({"id": "Y:c0", "net": "Y", "geometry": {"M1": [[2830, 720, 3150, 980]]}})
        q["candidates"].append({"net": "Y", "componentId": "Y:c0", "centerNm": [2990, 850]})
        r = select_access_points(q)
        self.assertEqual(r["status"], "available")
        self.assertEqual({n: a["selectedCount"] for n, a in r["signals"].items()}, {"A": 1, "Y": 1})
        q["components"][1]["geometry"]["M1"] = [[840, 720, 1000, 980]]
        self.assertIn("BLOCKED_M1_LANDING_CLEARANCE", rejected(q))

    def test_strict_integer_units_roles_and_geometry(self):
        for value in (True, 2.0, 3):
            q = fixture(); q["pinAccessCount"] = value
            with self.assertRaises(ValueError): select_access_points(q)
        for units in (None, "um", "dbu"):
            q = fixture(); q["units"] = units
            with self.assertRaisesRegex(ValueError, "nm units"): select_access_points(q)
        q = fixture(); q["components"][0]["geometry"]["M1"][0][0] = 1.5
        with self.assertRaises(ValueError): select_access_points(q)
        q = fixture(); q["candidates"][0]["net"] = "VDD"
        with self.assertRaisesRegex(ValueError, "SIGNAL"): select_access_points(q)

    def test_geometry_hash_and_qualification_limits(self):
        q = fixture(); one = select_access_points(q)
        q["components"][0]["geometry"]["M1"][0][2] += 1
        two = select_access_points(q)
        self.assertNotEqual(one["sourceGeometrySha256"], two["sourceGeometrySha256"])
        q["pinAccessCount"] = 1
        self.assertEqual(two["sourceGeometrySha256"], select_access_points(q)["sourceGeometrySha256"])
        self.assertIn("not independently extracted", one["connectivityScope"])
        self.assertIn("not full PDK DRC/notch/boundary", one["clearanceScope"])
        self.assertEqual(one["qualification"], "NOT_QUALIFIED_PROTOTYPE")

    def test_cli_available_unavailable_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            helper = Path(__file__).with_name("pin_access_policy.py")
            for expected in ("available", "unavailable"):
                q = fixture()
                if expected == "unavailable": q["candidates"] = []
                req, out = Path(temp)/(expected+".request.json"), Path(temp)/(expected+".output.json")
                req.write_text(json.dumps(q))
                cmd = [sys.executable, str(helper), "--request", str(req), "--output", str(out)]
                process = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(process.returncode, 0 if expected == "available" else 2, process.stderr)
                r = json.loads(out.read_text())
                self.assertEqual(r["status"], expected)
                self.assertEqual(r["requestSha256"], hashlib.sha256(req.read_bytes()).hexdigest())
                self.assertEqual(r["helperSha256"], hashlib.sha256(helper.read_bytes()).hexdigest())
                before = out.read_bytes()
                self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)
                self.assertEqual(out.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
