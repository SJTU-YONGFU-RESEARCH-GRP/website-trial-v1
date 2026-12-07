import copy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import router_access_policy as module
from router_access_policy import (GRID, SCHEMA, PolicyError, choose, decode_policy,
                                  encode_policy, global_point, parse_active_dump)

HASH = "a" * 64


def policy():
    return {"schemaVersion": SCHEMA, "count": 1, "phase": 0,
            "globalGridNm": dict(GRID), "gdsSha256": HASH,
            "profileSha256": HASH, "vectorSha256": HASH,
            "masterGeometrySha256": HASH, "signalPins": ["A", "Y"], "unannotatedLefSha256": HASH}


def ap(aid, x=230, y=170, layer="met1", directions=("UP",), low="OnGrid"):
    return {"id": aid, "globalNm": [x, y], "point": [x, y], "layer": layer,
            "directions": list(directions), "lowType": low, "highType": "OnGrid"}


class PolicyTests(unittest.TestCase):
    def test_policy_roundtrip(self):
        self.assertEqual(decode_policy(encode_policy(policy())), policy())

    def test_strict_version_keys_integer_and_hashes(self):
        for key, value in (("count", True), ("count", 3), ("phase", False),
                           ("phase", 2), ("schemaVersion", "v0"),
                           ("gdsSha256", "x" * 64)):
            p = policy()
            p[key] = value
            with self.subTest(key=key, value=value), self.assertRaises(PolicyError):
                decode_policy(encode_policy(p))
        p = policy()
        p["extra"] = "ignored?"
        with self.assertRaises(PolicyError):
            decode_policy(encode_policy(p))

    def test_fixed_grid_cannot_be_tuned_per_vector(self):
        for name in GRID:
            p = policy()
            p["globalGridNm"][name] += 1
            with self.subTest(name=name), self.assertRaises(PolicyError):
                decode_policy(encode_policy(p))

    def test_encoding_rejects_untrusted_garbage(self):
        for text in ("{}", "v0:e30", "v1:%%%", "v1:W10"):
            with self.subTest(text=text), self.assertRaises(PolicyError):
                decode_policy(text)

    def test_exact_count_is_subset_not_physical_maximum(self):
        chosen, eligible = choose([ap(3, 690), ap(1), ap(2, 1150)], 2, 0)
        self.assertEqual([a["id"] for a in chosen], [1, 3])
        self.assertEqual(len(eligible), 3)

    def test_deterministic_input_order_independent(self):
        records = [ap(8, 690), ap(7)]
        self.assertEqual(choose(records, 1, 0), choose(list(reversed(records)), 1, 0))

    def test_phase_is_global_y_index_not_local_row_or_300_grid(self):
        selected, _ = choose([ap(1, 230, 170), ap(2, 230, 510)], 1, 1)
        self.assertEqual(selected[0]["id"], 2)

    def test_only_computed_on_grid_met1_up(self):
        rejected = [ap(1, layer="met2"), ap(2, directions=("EAST",)),
                    ap(3, x=231), ap(4, y=171), ap(5, low="HalfGrid")]
        with self.assertRaisesRegex(PolicyError, "insufficient"):
            choose(rejected, 1, 0)

    def test_count2_does_not_invent_second_point(self):
        with self.assertRaisesRegex(PolicyError, "insufficient"):
            choose([ap(1)], 2, 0)

    def test_phase1_does_not_reassign_phase(self):
        with self.assertRaisesRegex(PolicyError, "insufficient"):
            choose([ap(1)], 1, 1)

    def test_duplicate_centers_fail_closed(self):
        with self.assertRaisesRegex(PolicyError, "ambiguous"):
            choose([ap(1), ap(2)], 1, 0)

    def test_r0_and_fs_use_real_pa_oriented_points_plus_bbox_location(self):
        self.assertEqual(global_point([3910, 1530], [4600, 3400], "R0"), [8510, 4930])
        # MX PA point has already been reflected; getOrigin=[4600,8800] is WRONG.
        actual = global_point([1610, 1840], [4600, 6100], "MX")
        self.assertEqual(actual, [6210, 7940])
        with self.assertRaisesRegex(PolicyError, "insufficient"):
            choose([ap(1, *actual)], 1, 0)

    def test_unsupported_orientation_fails_closed(self):
        for orient in ("R90", "MY", "R180", "FS"):
            with self.subTest(orient=orient), self.assertRaises(PolicyError):
                global_point([0, 0], [0, 0], orient)

    def test_active_dump_preserves_pattern_signature(self):
        text = ("Inst: inv\n  iterm: A\n    pin (425, 510):\n"
                "      ap (3910, 1530) layer=met1 type=OnGrid/OnGrid UP \n")
        rows = parse_active_dump(text)
        self.assertEqual(rows[0]["instance"], "inv")
        self.assertEqual(rows[0]["bbox"], (425, 510))
        self.assertEqual(rows[0]["directions"], ["UP"])

    def test_active_dump_unknown_or_orphan_record_rejected(self):
        for text in ("bad", "  iterm: A", "    pin (0, 0):",
                     "      ap (1, 2) layer=met1 type=OnGrid/OnGrid UP "):
            with self.subTest(text=text), self.assertRaises(PolicyError):
                parse_active_dump(text)


class BindingTests(unittest.TestCase):
    def test_lef_property_parsing_and_exact_nonpolicy_bytes(self):
        original = "VERSION 5.8 ;\nMACRO cell\n  PIN A\n  END A\nEND cell\n"
        annotated = ("PROPERTYDEFINITIONS\n  MACRO ACG_ROUTER_ACCESS_V1 STRING ;\n"
                     "  PIN ACG_ROUTER_PIN_V1 STRING ;\nEND PROPERTYDEFINITIONS\n"
                     + original.replace("MACRO cell\n", "MACRO cell\n  PROPERTY "
                       'ACG_ROUTER_ACCESS_V1 "value" ;\n').replace("  PIN A\n",
                       '  PIN A\n    PROPERTY ACG_ROUTER_PIN_V1 "signal" ;\n'))
        parsed = module.parse_lef_policies(annotated)
        self.assertEqual(parsed["cell"], {"raw": "value", "pins": {"A": "signal"}})
        self.assertEqual(module.unannotated_lef(annotated), original)
        self.assertNotEqual(module.canonical_hash(original),
                            module.canonical_hash(original.replace("PIN A", "PIN B")))

    def test_duplicate_or_misplaced_pin_properties_fail(self):
        for text in ('MACRO c\nPROPERTY ACG_ROUTER_PIN_V1 "signal" ;\nEND c\n',
                     'MACRO c\nPIN A\nPROPERTY ACG_ROUTER_PIN_V1 "signal" ;\n'
                     'PROPERTY ACG_ROUTER_PIN_V1 "signal" ;\nEND A\nEND c\n'):
            with self.assertRaises(PolicyError):
                module.parse_lef_policies(text)

    def test_vector_semantics_bound_to_actual_transform(self):
        value = {"schemaVersion": "acg.router-access-vector.v1", "count": 1, "phase": 0,
                 "globalGridNm": GRID,
                 "instances": {"inv": {"orientation": "MX", "bboxLocationNm": [4600, 6100]}}}
        module.validate_vector(value, policy(), "inv", "MX", [4600, 6100])
        for key, replacement in (("count", 2), ("phase", 1), ("count", True),
                                 ("globalGridNm", dict(GRID, yOrigin=171))):
            other = copy.deepcopy(value)
            other[key] = replacement
            with self.subTest(key=key), self.assertRaises(PolicyError):
                module.validate_vector(other, policy(), "inv", "MX", [4600, 6100])
        with self.assertRaises(PolicyError):
            module.validate_vector(value, policy(), "inv", "MX", [4600, 8800])

    def test_profile_snapshot_mutation_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config"
            path.write_text("original")
            profile = Path(tmp) / "profile.json"
            profile.write_text(json.dumps({"schemaVersion": "acg.frozen-profile-inputs.v1",
                "files": [{"snapshot": str(path), "sha256": module.digest(path)}]}))
            module.validate_profile(profile)
            path.write_text("mutated")
            with self.assertRaisesRegex(PolicyError, "snapshot hash"):
                module.validate_profile(profile)

    def test_missing_imported_macro_or_only_pin_cannot_take_reference_fastpath(self):
        master = SimpleNamespace(getMTerms=lambda: [], getName=lambda: "cell",
                                 getLib=lambda: SimpleNamespace(getId=lambda: 1))
        inst = SimpleNamespace(getMaster=lambda: master)
        block = SimpleNamespace(getInsts=lambda: [inst], getAccessPoints=lambda: [],
                                getDbUnitsPerMicron=lambda: 1000)
        db = SimpleNamespace(getChip=lambda: SimpleNamespace(getBlock=lambda: block),
                             getTech=lambda: None)
        fake_odb = SimpleNamespace(dbDatabase=SimpleNamespace(create=lambda: db),
            read_db=lambda *args: None, dbStringProperty=SimpleNamespace(find=lambda *args: None),
            dumpAPs=lambda block, path: Path(path).write_text(""))
        texts = [('MACRO cell\nPROPERTY ACG_ROUTER_ACCESS_V1 "missing" ;\nEND cell\n',
                  "imported macro policy mismatch"),
                 ('MACRO cell\nPIN A\nPROPERTY ACG_ROUTER_PIN_V1 "signal" ;\nEND A\nEND cell\n',
                  "pin policy without macro")]
        with tempfile.TemporaryDirectory() as tmp:
            src, dst, report, lef = [Path(tmp)/n for n in ("in.odb", "out.odb", "report.json", "c.lef")]
            src.write_bytes(b"fake DB for fastpath regression")
            for text, message in texts:
                lef.write_text(text)
                with patch.dict("sys.modules", {"odb": fake_odb}), patch.object(
                        module, "validate_tracks", return_value={}):
                    with self.subTest(message=message), self.assertRaisesRegex(PolicyError, message):
                        module.run_filter(src, dst, report, lef=lef)
                self.assertFalse(dst.exists())
                self.assertFalse(report.exists())


class AccessClassTests(unittest.TestCase):
    @staticmethod
    def plan(index, actual, selected, mpin="same-pin"):
        return {"activeIndex": index, "mpin": mpin,
                "actual": [{"id": x} for x in actual],
                "selected": [{"id": x} for x in selected]}

    def test_different_native_patterns_retain_independent_subsets(self):
        module.validate_access_classes([self.plan(0, [1, 2], [1]),
                                        self.plan(1, [3, 4], [4])])

    def test_same_pattern_identical_selection_is_shared(self):
        module.validate_access_classes([self.plan(0, [1, 2], [1]),
                                        self.plan(0, [1, 2], [1])])

    def test_same_pattern_conflicting_subsets_reject(self):
        with self.assertRaisesRegex(PolicyError, "conflicting selections"):
            module.validate_access_classes([self.plan(0, [1, 2], [1]),
                                            self.plan(0, [1, 2], [2])])

    def test_actual_id_shared_between_pattern_indices_rejects(self):
        with self.assertRaisesRegex(PolicyError, "multiple patterns"):
            module.validate_access_classes([self.plan(0, [1, 2], [1]),
                                            self.plan(1, [2, 3], [3])])

    def test_same_pattern_inconsistent_ids_rejects(self):
        with self.assertRaisesRegex(PolicyError, "inconsistent native IDs"):
            module.validate_access_classes([self.plan(0, [1, 2], [1]),
                                            self.plan(0, [1, 3], [1])])

    def test_selected_id_cannot_come_from_another_class(self):
        with self.assertRaisesRegex(PolicyError, "outside active class"):
            module.validate_access_classes([self.plan(0, [1, 2], [3])])

    def test_inactive_pattern_ids_preserved_and_mutation_detected(self):
        before = {1: {"id": 1}, 2: {"id": 2}, 9: {"id": 9, "inactive": True}}
        after = {1: {"id": 1}, 9: {"id": 9, "inactive": True}}
        module.validate_native_retention(before, after, {2})
        missing_inactive = {1: {"id": 1}}
        mutated_inactive = {1: {"id": 1}, 9: {"id": 9, "inactive": False}}
        fabricated_id = {**after, 10: {"id": 10}}
        for changed in (missing_inactive, mutated_inactive, fabricated_id):
            with self.subTest(changed=changed), self.assertRaises(PolicyError):
                module.validate_native_retention(before, changed, {2})


class InputSnapshotTests(unittest.TestCase):
    def test_cached_json_and_file_bytes_read_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"vector.json"
            path.write_text('{"instances": {}}')
            cache = module.VerifiedInputs()
            original = Path.read_bytes
            calls = []
            def counted(p):
                calls.append(str(p))
                return original(p)
            with patch.object(Path, "read_bytes", counted):
                first = cache.json(path)
                for _ in range(100):
                    self.assertIs(cache.json(path), first)
                    self.assertEqual(cache.hash(path), module.hashlib.sha256(b'{"instances": {}}').hexdigest())
                self.assertEqual(calls, [str(path)])
                cache.revalidate()
                self.assertEqual(calls, [str(path), str(path)])

    def test_every_bound_input_and_profile_snapshot_revalidated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = [root/name for name in ("input.odb", "source.lef", "candidate.gds",
                                            "vector.json", "config.json")]
            for path in files:
                path.write_text("original")
            profile = root/"profile.json"
            profile.write_text(json.dumps({"schemaVersion": "acg.frozen-profile-inputs.v1",
                "files": [{"snapshot": str(files[-1]), "sha256": module.digest(files[-1])}]}))
            files.append(profile)
            for changed in files:
                cache = module.VerifiedInputs()
                for path in files:
                    cache.read(path)
                cache.profile(profile)
                original = changed.read_bytes()
                try:
                    changed.write_bytes(original+b"changed")
                    with self.subTest(path=changed.name), self.assertRaisesRegex(PolicyError, "changed before output"):
                        cache.revalidate()
                finally:
                    changed.write_bytes(original)

    def test_missing_cached_file_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"input.odb"
            path.write_bytes(b"original")
            cache = module.VerifiedInputs()
            cache.read(path)
            path.unlink()
            with self.assertRaisesRegex(PolicyError, "changed before output"):
                cache.revalidate()

    def test_master_cache_identity_includes_library(self):
        def master(lib):
            return SimpleNamespace(getLib=lambda: SimpleNamespace(getId=lambda: lib),
                                   getName=lambda: "same_name")
        self.assertNotEqual(module.master_key(master(1)), module.master_key(master(2)))

    def test_actual_ap_index_preserves_ambiguity_and_library_scope(self):
        def point(aid, library):
            master = SimpleNamespace(getLib=lambda: SimpleNamespace(getId=lambda: library))
            pin = SimpleNamespace(getMTerm=lambda: SimpleNamespace(getMaster=lambda: master),
                                  getId=lambda: 1)
            return SimpleNamespace(getMPin=lambda: pin, getId=lambda: aid,
                getPoint=lambda: [230, 170], getLayer=lambda: SimpleNamespace(getName=lambda: "met1"),
                hasAccess=lambda direction: direction == "UP")
        indexed = module.index_actual_access_points([point(1, 1), point(2, 1), point(3, 2)])
        self.assertEqual(len(next(iter(indexed[(1, 1)].values()))), 2)
        self.assertEqual(len(next(iter(indexed[(2, 1)].values()))), 1)

    def test_filtered_active_index_still_rejects_wrong_instance(self):
        plans = [{"instance": "inv", "pin": "A", "selected": [ap(1)]}]
        wrong = "Inst: other\n  iterm: A\n    pin (0, 0):\n      ap (230, 170) layer=met1 type=OnGrid/OnGrid UP \n"
        with self.assertRaisesRegex(PolicyError, "differs from selected"):
            module.validate_filtered_active(plans, wrong)


if __name__ == "__main__":
    unittest.main()
