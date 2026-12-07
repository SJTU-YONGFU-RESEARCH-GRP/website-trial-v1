import hashlib
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from m02_web_layout_entry import refresh_completed_layouts, standalone_official, write_catalog


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(data))
    return reference(path)


def reference(path):
    return dict(path=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())


class CatalogRefreshTest(unittest.TestCase):
    def test_fixed_clock_failure_requires_selected_terminal_log(self):
        from m02_publish_fixed_layouts import stopped_clock_branch
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(stopped_clock_branch(dict(state='worker-lock-held'),root))
            for stem, stage, name in [('routing','grt','run'),('detail','route','detail'),('finish','finish','finish')]:
                req = save(root/(stem+'-inputs.json'),{})
                log = root/(name+'.log')
                log.write_text('partial progress')
                terminal = dict(request=req,status='failed',log=reference(log),error='Command timed out after 3600 seconds')
                path = root/(stem+'-result.json')
                state = dict(stage=stem,state='failed',request=req,result=save(path,terminal))
                self.assertEqual(stopped_clock_branch(state,root),dict(stage=stage,type='TimeoutExpired',seconds=3600))
                other = root/'unrelated.log'
                other.write_text('partial progress')
                state['result'] = save(path,dict(terminal,log=reference(other)))
                with self.assertRaisesRegex(ValueError,'another stage'):
                    stopped_clock_branch(state,root)

    def test_partial_official_requires_same_point_seed_and_native_metrics(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root/"13"
            source = root/"09"
            folder = target/"sampled-ibex-pairs/seed-1"
            attempt = source/"sampled-ibex-pairs/seed-1/official-attempt-1"
            request = save(target/"request.json", {"seed":1})
            other = save(source/"request.json", {"seed":1})
            sample = dict(point=dict(pointId="m02-13"), seed=1, reference=request)
            save(target/"sampled-ibex-requests.json", dict(requests=[sample]))
            gds = dict(path=str(attempt/"artifacts/gds.gds"),sha256="a"*64)
            metrics = dict(areaUm2=100)
            result = save(attempt/"result.json", dict(artifacts=dict(gds=gds),metrics=metrics))
            native = dict(seeds=dict(seed=1),metrics=metrics,result=result,request=other)
            original = save(attempt/"official-readback.json",native)
            shared = dict(native,request=request,targetPoint="m02-13",sourcePoint="m02-09",sourceReadback=original)
            def check(record):
                binding = save(folder/"official-reuse.json",record)
                return standalone_official(dict(point="m02-13",seed=1,officialReadback=binding),root)
            self.assertEqual(check(shared),dict(official=dict(gds=gds,metrics=metrics)))
            for changes in (dict(targetPoint="m02-40"),dict(seeds=dict(seed=2)),dict(metrics=dict(areaUm2=10))):
                with self.assertRaises(ValueError):
                    check(dict(shared,**changes))

    def test_pair_promotion_retry_and_withdrawal(self):
        import gdstk
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = dict(point="m02-30", seed=1, branch="research", stage="global-route")
            preview = dict(point="m02-09", seed=1, branch="research", stage="global-route")
            baseline = write_catalog([other, preview], root).stem.removeprefix("web-layouts-")
            plan = save(root/"recovery/prepared.json", dict(point="m02-09", seed=1))
            branches = {}
            for size, side in enumerate(("official", "research"), start=1):
                folder = root/"recovery"/side
                folder.mkdir()
                lib = gdstk.Library()
                cell = lib.new_cell("buffer").add(gdstk.rectangle((0,0),(size,2),layer=68,datatype=20))
                top = lib.new_cell("ibex_top")
                top.add(gdstk.rectangle((0,0),(1500,1500),layer=69,datatype=20))
                top.add(gdstk.Reference(cell, columns=501, rows=501, spacing=(3,3)))
                lib.write_gds(folder/"final.gds")
                gds = reference(folder/"final.gds")
                metrics = dict(areaUm2=size*2, powerW=0.002, maxFrequencyMHz=80)
                finish = save(folder/"finish.json", dict(gds=gds, metrics=metrics))
                branches[side] = dict(verifiedThrough="finish", receipt=finish, gds=gds, metrics=metrics)
            delta = dict(areaUm2=2, powerW=0, maxFrequencyMHz=0)
            comparison = save(root/"recovery/paired-comparison.json", dict(
                point="m02-09", seed=1, plan=plan, researchMinusOfficial=delta,
                finishes={s:v["receipt"] for s,v in branches.items()},
                **{s:v["metrics"] for s,v in branches.items()}))
            state = dict(plan=plan, comparison=comparison, branches=branches)
            row = dict(pointId="m02-09", seed=1, status="verified", comparison=comparison, researchMinusOfficial=delta, routingRecovery=state)
            def refresh(pairs):
                return refresh_completed_layouts(root, dict(pairs=pairs), base_digest=baseline)
            self.assertEqual(refresh([]), baseline)
            digest = refresh([row])
            self.assertNotEqual(digest, baseline)
            entries = json.loads((root/f"web-layouts-{digest}.json").read_text())
            self.assertIn(other, entries)
            pair = [r for r in entries if r["point"]=="m02-09"]
            self.assertEqual(len(pair), 2)
            for item in pair:
                source = branches[item["branch"]]
                self.assertEqual(item["stage"], "finish")
                self.assertEqual(item["metrics"], source["metrics"])
                self.assertEqual(item["gds"]["sha256"], source["gds"]["sha256"])
                report = root/item["comparison"]["file"]
                self.assertEqual(reference(report)["sha256"], item["comparison"]["sha256"])
                public = json.loads(report.read_text())
                self.assertEqual(public["sourceSha256"], comparison["sha256"])
                self.assertEqual(public["researchMinusOfficial"], delta)
                self.assertNotIn(str(root), report.read_text())
            if os.environ.get("M02_TEST_LAYOUT_BROWSER") == "1":
                repo = Path(__file__).resolve().parents[2]
                verifier = repo/"evidence/acg-m02-architecture-doe-v1/verify-web-layouts.mts"
                fixture = write_catalog(pair, root).stem.removeprefix("web-layouts-")
                subprocess.run([repo/"node_modules/.bin/tsx", verifier, fixture], cwd=repo,
                               env=dict(os.environ,M02_TEST_LAYOUT_ROOT=str(root)), check=True, timeout=90)
            self.assertEqual(refresh([row]), digest)
            variant_root = root/"recovery"
            library = save(variant_root/"buffer.lib.json", {"load":17})
            admission = save(variant_root/"admission.json", {"point":"m02-09"})
            save(variant_root/"sampled-library.json", dict(point="m02-09", views=dict(liberty=library), admission=admission))
            grid = save(variant_root/"selected-load-grid.json", dict(library=library, loadFarads=[17e-15]))
            variant = dict(row, bufferGrid=dict(selectedGrid=grid), libraryAdmission=dict(receipt=admission))
            with_grid = refresh([dict(row, bufferGridVariants=[variant])])
            entries = json.loads((root/f"web-layouts-{with_grid}.json").read_text())
            treatment = [r for r in entries if "bufferGrid" in r]
            self.assertEqual({r["branch"] for r in treatment}, {"official","research"})
            for entry in treatment:
                report = json.loads((root/entry['comparison']['file']).read_bytes())
                self.assertEqual(report['bufferGridSha256'], grid['sha256'])
            self.assertTrue(all(r["bufferGrid"] == dict(sha256=grid["sha256"], loadFf=[17.0]) for r in treatment))
            self.assertEqual(refresh([dict(row, bufferGridVariants=[variant])]), with_grid)
            with self.assertRaisesRegex(ValueError, "different sampled pair"):
                refresh([dict(row, bufferGridVariants=[dict(variant,seed=2)])])
            grid = save(variant_root/"selected-load-grid.json", dict(library=library, loadFarads=[17e-15], slewSeconds=[12e-12,335e-12]))
            variant["bufferGrid"]["selectedGrid"] = grid
            with_slews = refresh([dict(row, bufferGridVariants=[variant])])
            entries = json.loads((root/f"web-layouts-{with_slews}.json").read_text())
            group = [entry for entry in entries if entry["point"] == row["pointId"]]
            grids = [entry["bufferGrid"] for entry in group if "bufferGrid" in entry]
            self.assertEqual([g["inputSlewPs"] for g in grids], [[12,335],[12,335]])
            if os.environ.get("M02_TEST_LAYOUT_BROWSER") == "1":
                subprocess.run([repo/"node_modules/.bin/tsx", verifier, with_slews], cwd=repo,
                               env=dict(os.environ,M02_TEST_LAYOUT_ROOT=str(root),M02_TEST_LAYOUT_POINT_SEED="m02-09-1"),
                               check=True, timeout=90)
            self.assertEqual(refresh([row]), digest)
            row["researchMinusOfficial"] = dict(delta, areaUm2=-2)
            with self.assertRaisesRegex(ValueError, "differences disagree"):
                refresh([row])
            row["researchMinusOfficial"] = delta
            branches["official"]["metrics"]["areaUm2"] += 1
            with self.assertRaisesRegex(ValueError,"differs from selected branch"):
                refresh([row])
            self.assertEqual((root/"web-layouts-current.sha256").read_text().strip(), digest)
            self.assertEqual(refresh([]), baseline)

            placement_root = root/"seed-1/sampled-row-placement"
            placed, ppa, native, metrics = {}, {}, {}, {}
            for side in ("official", "research"):
                folder = placement_root/side/"attempt-1"
                results = folder/"work/results/sky130hd/ibex/m02"
                results.mkdir(parents=True)
                final = results/"6_final.gds"
                final.write_bytes(Path(branches[side]["gds"]["path"]).read_bytes())
                placed[side] = save(folder/"placed.json", dict(database={"path": str(results/"3_place.odb")}))
                stage = save(folder/"finish.json", dict(placement=placed[side], output=reference(final)))
                geometry = save(folder/"gds-readback.json", dict(placementMatchesDatabase=True, gds=reference(final)))
                native[side] = save(folder/"native-finish.json", dict(work=str(folder/"work")))
                metrics[side] = dict(areaUm2=2 if side=="official" else 4, powerW=0.002, maxFrequencyMHz=80)
                ppa[side] = save(folder/"ppa.json", dict(branch=side, stage=stage, native=native[side],
                                                       geometry=geometry, metrics=metrics[side]))
            placement = save(placement_root/"paired-placement.json", dict(point="m02-09", seed=1, branches=placed))
            archive = save(placement_root/"comparison.json", dict(branchPpa=ppa, native=native, metrics=metrics,
                                                                 researchMinusOfficial=delta))
            comparison = save(placement_root/"paired-comparison.json", dict(point="m02-09", seed=1,
                              placement=placement, native=archive, metrics=metrics, researchMinusOfficial=delta))
            # The research global-route preview already exists in the base catalog.
            # A newly finished official branch should appear alongside it before a pair finishes.
            from unittest.mock import patch
            final = dict(gds=reference(Path(placed["official"]["path"]).parent/
                                       "work/results/sky130hd/ibex/m02/6_final.gds"), metrics=metrics["official"])
            progress = dict(placement=placement, branches={"official": {"finalResult": final}, "research": {}})
            partial = dict(pointId="m02-09", seed=1, status="pending", pairedRowRouting=progress)
            with patch("m02_replay_paired_detail_place.sampled_routing_progress",return_value=progress):
                partial_digest = refresh([partial])
            partial_rows = json.loads((root/f"web-layouts-{partial_digest}.json").read_text())
            self.assertIn(preview, partial_rows)
            complete, = [r for r in partial_rows if r["branch"] == "official"]
            self.assertEqual(complete["gds"]["sha256"], final["gds"]["sha256"])
            self.assertNotIn("comparison", complete)
            # A final research layout can arrive before the same-policy comparison.
            # Keep the verified baseline control visible while the pair is pending.
            research_final = dict(gds=reference(Path(placed["research"]["path"]).parent/
                                        "work/results/sky130hd/ibex/m02/6_final.gds"),metrics=metrics["research"])
            research_first = dict(placement=placement,branches={"research":{"finalResult":research_final},"official":{}})
            mixed = dict(partial,pairedRowRouting=research_first,sharedOfficialReadback={"path":"control"})
            with patch("m02_replay_paired_detail_place.sampled_routing_progress",return_value=research_first), patch(
                    "m02_web_layout_entry.standalone_official",return_value={"official":final}) as check_control:
                mixed_digest = refresh([mixed])
                check_control.assert_called_once()
            mixed_rows = [entry for entry in json.loads((root/f"web-layouts-{mixed_digest}.json").read_text())
                          if entry["point"]=="m02-09"]
            self.assertEqual({r["branch"]:r["gds"]["sha256"] for r in mixed_rows},
                             {"official":final["gds"]["sha256"],"research":research_final["gds"]["sha256"]})
            self.assertTrue(all("comparison" not in r for r in mixed_rows))
            with patch("m02_replay_paired_detail_place.sampled_routing_progress",return_value=progress):
                with patch("m02_web_layout_entry.subprocess.run", side_effect=AssertionError("redundant render")):
                    self.assertEqual(refresh([partial]), partial_digest)
                png = root/complete["preview"]["file"]
                png.write_bytes(b"damaged")
                self.assertEqual(refresh([partial]), partial_digest)
                self.assertEqual(reference(png)["sha256"], complete["preview"]["sha256"])
            self.assertEqual(refresh([]), baseline)
            selected = dict(pointId="m02-09", seed=1, routingPolicy="paired-row-placement", status="verified",
                            pairedRowRouting=dict(placement=placement, comparison=comparison), comparison=comparison,
                            researchMinusOfficial=delta)
            digest = refresh([selected])
            rows = json.loads((root/f"web-layouts-{digest}.json").read_text())
            pair = [item for item in rows if item["point"]=="m02-09"]
            self.assertEqual({item["branch"] for item in pair}, {"official", "research"})
            for item in pair:
                self.assertEqual(item["metrics"], metrics[item["branch"]])
                self.assertEqual(item["stage"], "finish")
                self.assertTrue((root/item["preview"]["file"]).is_file())
                self.assertEqual(json.loads((root/item["comparison"]["file"]).read_text())["sourceSha256"],
                                 comparison["sha256"])
            if os.environ.get("M02_TEST_LAYOUT_BROWSER") == "1":
                fixture = write_catalog(pair, root).stem.removeprefix("web-layouts-")
                subprocess.run([repo/"node_modules/.bin/tsx", verifier, fixture], cwd=repo,
                               env=dict(os.environ,M02_TEST_LAYOUT_ROOT=str(root)), check=True, timeout=90)
            self.assertEqual(refresh([selected]), digest)
            selected["researchMinusOfficial"] = dict(delta, areaUm2=-2)
            with self.assertRaisesRegex(ValueError, "differences disagree"):
                refresh([selected])
            self.assertEqual((root/"web-layouts-current.sha256").read_text().strip(), digest)

            directory = root/("sampled-ibex-pairs-" + "a"*64)/"seed-1"
            research = directory/"research"
            control = directory/"official-attempt-1"
            product = Path("results/sky130hd/ibex/scan/6_final.gds")
            artifacts = {}
            for side, path in (("official", control/"artifacts/gds.gds"), ("research", research/"work"/product)):
                path.parent.mkdir(parents=True)
                path.write_bytes(Path(branches[side]["gds"]["path"]).read_bytes())
                artifacts[side] = reference(path)
            library_point = dict(pointId="m02-09", variables=dict(cell_height_tracks=9))
            request = save(directory/"request.json", dict(seed=1))
            settings = save(research/"pair-settings.json", dict(seed=1, reference=request,
                            sample=dict(point=library_point, seed=1, reference=request)))
            control_receipt = save(control/"result.json", dict(artifacts=dict(gds=artifacts["official"]),
                                   metrics=dict(areaUm2=2, powerW=.002)))
            native_result = dict(work=str(research/"work"), variant="sky130hd/ibex/scan",
                                 nativeArtifacts={str(product): dict(sha256=artifacts["research"]["sha256"])},
                                 nativeMetrics=dict(areaUm2=4, powerW=.002))
            floorplan = save(directory/"floorplan.json", {})
            treatment = save(research/"physical-result.json", dict(result=native_result, floorplan=floorplan))
            save(research/"finish.json", dict(source=floorplan, output=artifacts["research"]))
            baseline_report = dict(**library_point, settings=settings, treatment=treatment, reference=control_receipt,
                                   official=metrics["official"], research=metrics["research"], researchMinusOfficial=delta)
            comparison = save(directory/"paired-comparison.json", baseline_report)
            row = dict(pointId="m02-09", seed=1, status="verified", comparison=comparison, researchMinusOfficial=delta)
            digest = refresh([row])
            entries = json.loads((root/f"web-layouts-{digest}.json").read_text())
            pair = [item for item in entries if item["point"]=="m02-09"]
            self.assertEqual({item["branch"] for item in pair}, set(artifacts))
            for item in pair:
                self.assertEqual(item["gds"]["sha256"], artifacts[item["branch"]]["sha256"])
                self.assertEqual(item["metrics"], metrics[item["branch"]])
            if os.environ.get("M02_TEST_LAYOUT_BROWSER") == "1":
                fixture = write_catalog(pair, root).stem.removeprefix("web-layouts-")
                subprocess.run([repo/"node_modules/.bin/tsx", verifier, fixture], cwd=repo,
                               env=dict(os.environ,M02_TEST_LAYOUT_ROOT=str(root)), check=True, timeout=90)
            bad = dict(row, pointId="m02-30")
            with self.assertRaisesRegex(ValueError, "differs from its sample"):
                refresh([bad])
            self.assertEqual((root/"web-layouts-current.sha256").read_text().strip(), digest)

            preview = root/pair[0]["preview"]["file"]
            preview.unlink()
            self.assertEqual(refresh([row]), digest)
            self.assertEqual(reference(preview)["sha256"], pair[0]["preview"]["sha256"])
            preview.write_bytes(b"truncated preview")
            self.assertEqual(refresh([row]), digest)
            self.assertEqual(reference(preview)["sha256"], pair[0]["preview"]["sha256"])
            source = root/pair[0]["gds"]["file"]
            source.write_bytes(b"changed source")
            with self.assertRaisesRegex(ValueError, "GDS differs from catalog"):
                refresh([row])
            self.assertEqual((root/"web-layouts-current.sha256").read_text().strip(), digest)
