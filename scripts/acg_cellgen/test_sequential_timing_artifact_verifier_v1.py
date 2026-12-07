
"""Numeric replay and retained-artifact checks; no simulator is executed."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import sequential_direct as direct
import sequential_timing_artifact_verifier_v1 as verifier

PILOT = Path("/home/duhaochen/dtco-m2-inputs/sequential-tools/sequential-direct-compatibility-v1/actual-ff-pilot-preparation-v1")

class CrossingTests(unittest.TestCase):
    def test_interpolates_direction_and_threshold(self):
        t = {"time": [0., 1., 2., 3.], "x": [0., 0., 2., 0.]}
        self.assertAlmostEqual(verifier._crossing(t, "x", 1., True, 0., 1.), 1.5)
        self.assertAlmostEqual(verifier._crossing(t, "x", 1., False, 0., 1.), 2.5)
        with self.assertRaisesRegex(ValueError, "sample gap"):
            verifier._crossing(t, "x", 1., True, 0., .9)
        with self.assertRaisesRegex(ValueError, "absent"):
            verifier._crossing(t, "x", 3., True, 0., 1.)

    def test_bounded_edge_rejects_recross_touch_and_missing_coverage(self):
        def check(values, start=0., end=6., gap=1.):
            trace={"time":list(map(float,range(len(values)))), "q":values}
            return verifier._validate_transition(trace,"q",0.,1.,True,start,end,gap)
        self.assertEqual(len(check([0.,0.,.1,.3,.6,.9,1.])),3)
        for values in ([0.,.3,.1,.4,.6,.9,1.], [0.,.1,.5,.4,.6,.9,1.],
                       [0.,.1,.2,.1,.6,.9,1.], [0.,.1,.3,.2,.6,.9,1.]):
            with self.subTest(values=values), self.assertRaises(ValueError): check(values)
        with self.assertRaisesRegex(ValueError,"coverage"): check([0.,0.,.1,.3,.6,.9,1.],start=-1.)
        with self.assertRaisesRegex(ValueError,"sample gap"): check([0.,0.,.1,.3,.6,.9,1.],gap=.9)
        with self.assertRaises(ValueError): check([0.,0.,.1,.3,.6,.9,1.],start=4.)

@unittest.skipUnless((PILOT/"actual-timing-run/runs.json").exists(), "retained native pilot unavailable")
class RetainedPilotTests(unittest.TestCase):
    def setUp(self):
        self.request = json.loads((PILOT/"request.json").read_text())
        self.runs = PILOT/"actual-timing-run/runs.json"
    def test_actual_point_is_partial_and_never_eligible(self):
        result = verifier.verify(self.request, direct.reference(self.runs))
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["timingArtifacts"], "VERIFIED_PARTIAL")
        self.assertEqual(result["verifiedTimingPointCount"], 1)
        self.assertEqual(result["convergedTimingPointCount"], 0)
        self.assertFalse(result["timingDomainComplete"])
        self.assertFalse(result["eligibleForFlow"])
        self.assertEqual(result["constraintArtifacts"], "UNSUPPORTED")
        self.assertEqual(result["leakageArtifacts"], "UNSUPPORTED")
        point = next(iter(result["points"].values()))["coarse"]
        self.assertAlmostEqual(point["waveformTiming"]["sd_delay"], 3.8551572514169853e-10, delta=1e-20)
    def test_inventory_hash_tamper_is_rejected(self):
        ref = direct.reference(self.runs); ref["sha256"] = "0"*64
        self.assertEqual(verifier.verify(self.request, ref)["timingArtifacts"], "UNVERIFIED")
    def test_stale_producer_is_rejected(self):
        request = copy.deepcopy(self.request)
        request["bindings"]["directProducer"]["sha256"] = "0"*64
        self.assertEqual(verifier.verify(request, direct.reference(self.runs))["timingArtifacts"], "UNVERIFIED")
    def test_rehashed_changed_measurement_is_recomputed(self):
        runs = json.loads(self.runs.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            measurement = json.loads(Path(runs[0]["measurement"]["path"]).read_text())
            measurement["value"] *= 1.5
            m = Path(tmp)/"measurement.json"; m.write_text(json.dumps(measurement))
            runs[0]["measurement"] = direct.reference(m)
            inv = Path(tmp)/"runs.json"; inv.write_text(json.dumps(runs))
            result = verifier.verify(self.request, direct.reference(inv))
            self.assertEqual(result["timingArtifacts"], "UNVERIFIED")
            self.assertTrue(any("measurement/window mismatch" in issue for issue in result["issues"]))

    def test_rehashed_changed_waveform_is_recomputed(self):
        runs = json.loads(self.runs.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            measurement = json.loads(Path(runs[0]["measurement"]["path"]).read_text())
            wave = Path(tmp)/"waveform.dat"
            lines = Path(measurement["waveform"]["path"]).read_text().splitlines()
            for i in range(1, len(lines)):
                row = lines[i].split()
                if len(row) == 7:
                    row[4] = "0"
                    lines[i] = " ".join(row)
            wave.write_text(chr(10).join(lines)+chr(10))
            measurement["waveform"] = direct.reference(wave)
            m=Path(tmp)/"measurement.json"; m.write_text(json.dumps(measurement))
            runs[0]["measurement"] = direct.reference(m)
            inv=Path(tmp)/"runs.json"; inv.write_text(json.dumps(runs))
            result=verifier.verify(self.request,direct.reference(inv))
            self.assertEqual(result["timingArtifacts"], "UNVERIFIED")
            self.assertTrue(result["issues"])

    def test_modified_point_identity_and_reused_run_are_rejected(self):
        runs = json.loads(self.runs.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"runs.json"
            p.write_text(json.dumps(runs+runs))
            result=verifier.verify(self.request,direct.reference(p))
            self.assertEqual(result["timingArtifacts"],"UNVERIFIED")
            self.assertTrue(any("reused" in issue for issue in result["issues"]))

if __name__ == "__main__": unittest.main()
