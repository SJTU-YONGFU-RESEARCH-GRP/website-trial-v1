"""Export a verified routing readback and its rendered previews for DTCO Results."""
import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def file_ref(path, root):
    path = path.resolve(strict=True)
    relative = path.relative_to(root)
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"file": str(relative), "sha256": digest.hexdigest(), "sizeBytes": size}


def checked_gds(source, root):
    """Verify a downloadable routing artifact before staging its preview."""
    path = Path(source["path"]).resolve(strict=True)
    path.relative_to(root)
    limit = 32 * 1024**2
    if not 0 < path.stat().st_size <= limit:
        raise ValueError("GDS exceeds service limit")
    gds = file_ref(path, root)
    if gds["sha256"] != source["sha256"] or not 0 < gds["sizeBytes"] <= limit:
        raise ValueError("GDS differs from routing readback")
    return path, gds


def export(pair, previews, root):
    record = json.loads(pair.read_text())
    render = json.loads((previews / "readback.json").read_text())
    rows = []
    for branch in ("official", "research"):
        native = record["branches"][branch]
        stage = native["verifiedThrough"]
        source = native["gds"] if stage == "finish" else native["layoutPreview"]["gds"]
        gds = file_ref(Path(source["path"]), root)
        frame = render[branch]
        item = frame["result"]
        if not (stage in ("global-route", "finish") and frame["stage"] == stage
                and item["status"] == "available" and item["topCell"] == "ibex_top"
                and item["sourceSha256"] == gds["sha256"] == source["sha256"]
                and frame["inputBytes"] == gds["sizeBytes"]):
            raise ValueError(f"Unmatched layout for {branch}")
        rows.append(dict(point=record["point"], seed=record["seed"], branch=branch, stage=stage,
                         gds=gds, preview=file_ref(previews / (branch + ".png"), root)))
    return rows


def checked_receipt(ref, expected, root):
    path = Path(ref["path"]).resolve(strict=True)
    path.relative_to(root)
    if path != expected.resolve(strict=True):
        raise ValueError("Receipt belongs to a different branch or stage")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError("Receipt digest mismatch")
    return json.loads(data)


def placement_comparison(record, root):
    point, seed = record["point"], record["seed"]
    manifest = record["placement"]
    folder = Path(manifest["path"]).parent
    if folder.name != "sampled-row-placement" or folder.parent.name != f"seed-{seed}":
        raise ValueError("Unexpected paired placement directory")
    placement = checked_receipt(manifest, folder/"paired-placement.json", root)
    published = checked_receipt(record["comparison"], folder/"paired-comparison.json", root)
    if ((placement["point"], placement["seed"]) != (point, seed)
            or (published["point"], published["seed"], published["placement"]) != (point, seed, manifest)):
        raise ValueError("Selected pair differs from published placement")
    native = checked_receipt(published["native"], folder/"comparison.json", root)
    if (native["metrics"] != published["metrics"]
            or native["researchMinusOfficial"] != published["researchMinusOfficial"]):
        raise ValueError("Placement comparison differs from native metrics")
    branches = {}
    for side in ("official", "research"):
        placed = placement["branches"][side]
        attempt = Path(placed["path"]).parent
        if attempt.parent != folder/side or not attempt.name.startswith("attempt-"):
            raise ValueError("Unexpected paired placement attempt")
        placement_record = checked_receipt(placed, attempt/"placed.json", root)
        ppa = checked_receipt(native["branchPpa"][side], attempt/"ppa.json", root)
        stage = checked_receipt(ppa["stage"], attempt/"finish.json", root)
        geometry = checked_receipt(ppa["geometry"], attempt/"gds-readback.json", root)
        expected_gds = Path(placement_record["database"]["path"]).with_name("6_final.gds")
        expected_gds.relative_to(attempt/"work/results")
        checked_receipt(ppa["native"], attempt/"native-finish.json", root)
        if (Path(geometry["gds"]["path"]) != expected_gds or ppa["branch"] != side or ppa["metrics"] != native["metrics"][side]
                or ppa["native"] != native["native"][side] or stage["placement"] != placed
                or stage["output"] != geometry["gds"] or geometry["placementMatchesDatabase"] is not True):
            raise ValueError("Final placement geometry or measurements differ from branch")
        branches[side] = dict(gds=geometry["gds"], metrics=ppa["metrics"])
    return branches, published


def baseline_comparison(record, root):
    point, seed = record["point"], record["seed"]
    reference = record["baseline"]
    folder = Path(reference["path"]).parent
    if folder.name != f"seed-{seed}" or not re.fullmatch(r"sampled-ibex-pairs(?:-[0-9a-f]{64})?", folder.parent.name):
        raise ValueError("Unexpected baseline experiment directory")
    report = checked_receipt(reference, folder/"paired-comparison.json", root)
    research_dir = folder/"research"
    settings = checked_receipt(report["settings"], research_dir/"pair-settings.json", root)
    sample = settings["sample"]
    if (report["pointId"] != point or sample["point"] != dict(pointId=point, variables=report["variables"])
            or settings["seed"] != seed or sample["seed"] != seed or sample["reference"] != settings["reference"]):
        raise ValueError("Selected baseline differs from its sample")
    treatment = checked_receipt(report["treatment"], research_dir/"physical-result.json", root)
    native = treatment["result"]
    variant = Path(native["variant"])
    if variant.is_absolute() or ".." in variant.parts or Path(native["work"]) != research_dir/"work":
        raise ValueError("Unexpected research work directory")
    product = Path("results")/variant/"6_final.gds"
    gds = native["nativeArtifacts"][str(product)]
    research_gds = dict(path=str(research_dir/"work"/product), sha256=gds["sha256"])
    if (research_dir/"finish.json").is_file():
        stage = json.loads((research_dir/"finish.json").read_text())
    else:
        raise ValueError("Missing research finish receipt")
    if stage["output"] != research_gds or stage["source"] != treatment["floorplan"]:
        raise ValueError("Final research GDS differs from stage output")
    official_dir = Path(report["reference"]["path"]).parent
    if official_dir.parent != folder or record.get("shared"):
        shared = checked_receipt(record["shared"], folder/"official-reuse.json", root)
        if shared["result"] != report["reference"] or shared["request"] != settings["reference"]:
            raise ValueError("Shared baseline control differs from assigned request")
    if official_dir.parent.name != f"seed-{seed}" or not official_dir.name.startswith("official-attempt-"):
        raise ValueError("Unexpected official baseline attempt")
    official = checked_receipt(report["reference"], official_dir/"result.json", root)
    official_gds = official["artifacts"]["gds"]
    if (Path(official_gds["path"]) != official_dir/"artifacts/gds.gds"
            or any(value != report["official"][key] for key, value in official["metrics"].items())
            or any(value != report["research"][key] for key, value in native["nativeMetrics"].items())):
        raise ValueError("Baseline products differ from final comparison")
    return dict(official=dict(gds=official_gds, metrics=report["official"]),
                research=dict(gds=research_gds, metrics=report["research"])), report


def standalone_official(record, root):
    ref = record["officialReadback"]
    path = Path(ref["path"])
    shared = path.name == "official-reuse.json"
    folder = path.parent if shared else path.parent.parent
    point, seed = record["point"], record["seed"]
    if folder.name != f"seed-{seed}" or not re.fullmatch(r"sampled-ibex-pairs(?:-[0-9a-f]{64})?", folder.parent.name):
        raise ValueError("Official layout seed directory differs")
    assignment = folder.parent.parent/"sampled-ibex-requests.json"
    assignment.resolve(strict=True).relative_to(root)
    sample, = [sample for sample in json.loads(assignment.read_bytes())["requests"]
               if sample["point"]["pointId"] == point and sample["seed"] == seed]
    receipt = checked_receipt(ref, folder/"official-reuse.json" if shared else path.parent/"official-readback.json", root)
    if receipt["request"] != sample["reference"] or receipt["seeds"]["seed"] != seed:
        raise ValueError("Official layout differs from selected point or seed")
    native_ref = receipt["sourceReadback"] if shared else ref
    attempt = Path(native_ref["path"]).parent
    if not re.fullmatch(r"official-attempt-[0-9]+", attempt.name) or attempt.parent.name != folder.name:
        raise ValueError("Official layout attempt differs")
    native = checked_receipt(native_ref, attempt/"official-readback.json", root)
    if shared and (receipt["targetPoint"] != point or native["request"]["sha256"] != sample["reference"]["sha256"]
                   or any(native[k] != receipt[k] for k in ("result","metrics","seeds"))):
        raise ValueError("Shared official layout differs from source readback")
    result = checked_receipt(native["result"], attempt/"result.json", root)
    gds = result["artifacts"]["gds"]
    if Path(gds["path"]) != attempt/"artifacts/gds.gds" or any(
            native["metrics"][key] != value for key,value in result["metrics"].items()):
        raise ValueError("Official GDS or measurements differ from native result")
    return dict(official=dict(gds=gds, metrics=native["metrics"]))


def render_preview(path, digest, store, root, label, python=sys.executable):
    from PIL import Image
    renderer = Path(__file__).resolve().parents[1] / "acg/render.py"
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        work = Path(tmp)
        (work / "input").mkdir()
        shutil.copyfile(path, work / "input/layout.gds")
        subprocess.run([python, str(renderer), "--input", "input", "--output",
                        "preview", "--chip-overview"], cwd=work, timeout=20, check=True, stdout=sys.stderr)
        item, = json.loads((work / "preview/manifest.json").read_text())["results"]
        if (item.get("status"), item.get("topCell"), item.get("sourceSha256")) != ("available", "ibex_top", digest):
            raise ValueError(f"Renderer rejected {label}")
        png = work / "preview/layout.png"
        with Image.open(png) as image:
            if image.format != "PNG" or image.size != (1400, 900):
                raise ValueError("Unexpected preview")
            image.verify()
        fingerprint = file_ref(png, root)
        target = store / (fingerprint["sha256"] + ".png")
        png.replace(target)
        return dict(fingerprint, file=str(target.relative_to(root)))


def publish_catalog(pairs, root, *, previous=None):
    rows = []
    seen = set()
    rendered = {}
    store = root / "web-layout-previews"
    store.mkdir(exist_ok=True)
    for pair in pairs:
        record = json.loads(pair.read_text())
        point, seed = record["point"], record["seed"]
        if not re.fullmatch(r"m02-(0[1-9]|[1-3][0-9]|4[0-8])", point) or type(seed) != int or seed not in (1, 2, 3):
            raise ValueError("Unknown sampled point or seed")
        placement = None
        if "placementFinishes" in record:
            from m02_replay_paired_detail_place import sampled_routing_progress
            manifest = record["placement"]
            folder = Path(manifest["path"]).parent
            if folder.name != "sampled-row-placement" or folder.parent.name != f"seed-{seed}":
                raise ValueError("Unexpected sampled placement directory")
            handoff = checked_receipt(manifest, folder/"paired-placement.json", root)
            if handoff["point"] != point or handoff["seed"] != seed:
                raise ValueError("Sampled layout belongs to another point or seed")
            progress = sampled_routing_progress(folder.parent, handoff, seed)
            placement = {}
            for side, result in record["placementFinishes"].items():
                if result != progress["branches"][side].get("finalResult") or not result:
                    raise ValueError("Sampled layout differs from completed branch")
                placement[side] = dict(gds=result["gds"], metrics=result["metrics"])
            if "officialReadback" in record:
                if "official" in placement:
                    raise ValueError("Two official layouts supplied for one result")
                placement.update(standalone_official(record, root))
        elif "officialReadback" in record:
            placement = standalone_official(record, root)
        elif "baseline" in record:
            placement, _ = baseline_comparison(record, root)
        elif "placement" in record:
            placement, _ = placement_comparison(record, root)
        else:
            plan_path = Path(record["plan"]["path"])
            plan = checked_receipt(record["plan"], plan_path.parent / "prepared.json", root)
            if (plan["point"], plan["seed"]) != (point, seed):
                raise ValueError("Selected point or seed differs from routing plan")
        if (point, seed) in seen:
            raise ValueError("Duplicate point and seed")
        seen.add((point, seed))
        for branch in (placement if placement is not None else ("official", "research")):
            if placement is not None:
                source = placement[branch]["gds"]
                metrics = placement[branch]["metrics"]
                stage = "finish"
            else:
                native = record["branches"][branch]
                side_dir = plan_path.parent / branch
                metrics = {}
                if native["verifiedThrough"] == "finish":
                    finish = native["receipt"]
                    if native.get("shared"):
                        shared = checked_receipt(native["shared"], side_dir / "shared-finish.json", root)
                        if shared["plan"] != record["plan"] or shared["finish"] != finish or branch != "official":
                            raise ValueError("Mismatched shared official finish")
                        side_dir = Path(shared["sourcePlan"]["path"]).parent / branch
                    receipt = checked_receipt(finish, side_dir / "finish.json", root)
                    if receipt["gds"] != native["gds"]:
                        raise ValueError("Final GDS differs from finish receipt")
                    if receipt["metrics"] != native["metrics"]:
                        raise ValueError("Final measurements differ from finish receipt")
                    metrics = receipt["metrics"]
                    source = native["gds"]
                    stage = "finish"
                elif "layoutPreview" in native:
                    checkpoint = native["layoutPreview"]
                    stage = checkpoint["checkpoint"]
                    if stage != "global-route":
                        raise ValueError("Unsupported layout checkpoint")
                    receipt = checked_receipt(checkpoint["receipt"], side_dir / "global-route-preview/preview.json", root)
                    if (receipt["point"], receipt["seed"], receipt["side"], receipt["checkpoint"], receipt["gds"]) != (
                            point, seed, branch, stage, checkpoint["gds"]):
                        raise ValueError("Checkpoint lineage mismatch")
                    source = checkpoint["gds"]
                else:
                    continue
            if stage == "finish":
                metrics = {key: metrics[key] for key in ("maxFrequencyMHz", "powerW", "areaUm2")}
                if any(type(value) not in (float, int) or not math.isfinite(value) or value <= 0
                       for value in metrics.values()):
                    raise ValueError("Invalid final PPA measurement")
            path, gds = checked_gds(source, root)
            digest = gds["sha256"]
            if digest not in rendered and previous:
                cached = previous.get((point, seed, branch), {})
                if cached.get("gds", {}).get("sha256") == digest:
                    preview = cached.get("preview", {})
                    fingerprint = preview.get("sha256", "")
                    if re.fullmatch(r"[0-9a-f]{64}", fingerprint):
                        png = store / (fingerprint + ".png")
                        if png.is_file() and file_ref(png, root) == preview:
                            rendered[digest] = preview
            if digest not in rendered:
                rendered[digest] = render_preview(path, digest, store, root, f"{point} {branch}")
            rows.append(dict(point=point, seed=seed, branch=branch, stage=stage,
                             gds=gds,
                             preview=rendered[digest], **({"metrics": metrics} if metrics else {})))
    if not rows:
        raise ValueError("No verified layouts to publish")
    return write_catalog(rows, root)


def write_catalog(rows, root):
    payload = (json.dumps(sorted(rows, key=lambda r: (r["point"], r["seed"], r["branch"])), indent=2) + "\n").encode()
    digest = hashlib.sha256(payload).hexdigest()
    target = root / ("web-layouts-" + digest + ".json")
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as staging:
        staging.write(payload)
    Path(staging.name).replace(target)
    return target


def refresh_completed_layouts(root, results, *, base_digest):
    """Publish verified branch outputs and add a comparison when the matched pair finishes."""
    pointer = root / "web-layouts-current.sha256"
    digest = pointer.read_text().strip() if pointer.exists() else base_digest
    def read_index(fingerprint):
        if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
            raise ValueError("Invalid layout catalog digest")
        content = (root / ("web-layouts-" + fingerprint + ".json")).read_bytes()
        if hashlib.sha256(content).hexdigest() != fingerprint:
            raise ValueError("Layout catalog differs from digest")
        return {(row["point"], row["seed"], row["branch"], row.get("bufferGrid", {}).get("sha256")): row for row in json.loads(content)}

    active = read_index(digest)
    indexed = read_index(base_digest)
    groups = {None: results['pairs']}
    metadata = {}
    for primary in results['pairs']:
        for row in primary.get('bufferGridVariants', []):
            if (row['pointId'], row['seed']) != (primary['pointId'], primary['seed']):
                raise ValueError('Grid variant belongs to a different sampled pair')
            binding = row['bufferGrid']['selectedGrid']
            folder = Path(binding['path']).parent
            audit = checked_receipt(binding, folder/'selected-load-grid.json', root)
            sample = json.loads((folder/'sampled-library.json').read_bytes())
            if sample['point'] != row['pointId'] or sample['views']['liberty'] != audit['library']:
                raise ValueError('Grid variant differs from its sampled library')
            if row.get('libraryAdmission', {}).get('receipt') != sample['admission']:
                raise ValueError('Grid variant differs from its library admission')
            evidence = row.get('comparison') or row.get('sharedOfficialReadback') or row.get('officialReadback')
            if evidence and not Path(evidence['path']).resolve(strict=True).is_relative_to(folder.resolve()):
                raise ValueError('Layout evidence belongs to a different buffer grid')
            digest_key = binding['sha256']
            metadata[digest_key] = dict(sha256=digest_key, loadFf=[float(format(v*1e15, '.12g')) for v in audit['loadFarads']])
            if 'slewSeconds' in audit:
                metadata[digest_key]['inputSlewPs'] = [float(format(v*1e12, '.12g')) for v in audit['slewSeconds']]
            groups.setdefault(digest_key, []).append(row)
    published = {}
    for key, pairs in groups.items():
        previous = {k[:3]:v for k,v in active.items() if k[3] == key}
        base = {k[:3]:v for k,v in indexed.items() if k[3] == key}
        for identity, entry in completed_layout_entries(root, pairs, previous, base).items():
            if key is not None:
                entry = dict(entry, bufferGrid=metadata[key])
            published[(*identity,key)] = entry
    indexed = published
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        if indexed != active:
            updated = write_catalog(indexed.values(), root)
            digest = updated.stem.removeprefix("web-layouts-")
        if indexed != active or not pointer.exists():
            staging = Path(tmp)/"current.sha256"
            staging.write_text(digest+"\n")
            staging.replace(pointer)
    return digest


def completed_layout_entries(root, pairs, active, indexed):
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        inputs = []
        for row in pairs:
            if row["status"] != "verified":
                point, seed = row["pointId"], row["seed"]
                ref = row.get("sharedOfficialReadback") or row.get("officialReadback")
                progress = row.get("pairedRowRouting", {})
                finishes = {side: branch["finalResult"] for side, branch in progress.get("branches", {}).items()
                            if branch.get("finalResult")}
                if finishes or (ref and (point, seed, "official") not in indexed):
                    pair = dict(point=point, seed=seed)
                    if finishes:
                        pair.update(placement=progress["placement"], placementFinishes=finishes)
                    if ref and "official" not in finishes and (point, seed, "official") not in indexed:
                        pair["officialReadback"] = ref
                    path = Path(tmp)/f"{point}-{seed}.json"
                    path.write_text(json.dumps(pair))
                    inputs.append((path,point,seed,None))
                continue
            candidates = [v for v in row.values() if isinstance(v, dict) and "branches" in v
                          and "plan" in v and v.get("comparison") == row["comparison"]]
            point, seed = row["pointId"], row["seed"]
            if row.get("routingPolicy") == "paired-row-placement":
                state = row["pairedRowRouting"]
                if state["comparison"] != row["comparison"]:
                    raise ValueError("Selected placement comparison differs from collection")
                pair = dict(point=point, seed=seed, placement=state["placement"], comparison=row["comparison"])
                branches, comparison = placement_comparison(pair, root)
                official, research = (branches[side]["metrics"] for side in ("official", "research"))
            elif candidates:
                state, = candidates
                pair = dict(point=point, seed=seed, plan=state["plan"], branches=state["branches"])
                comparison = checked_receipt(row["comparison"], Path(state["plan"]["path"]).parent/"paired-comparison.json", root)
                if (comparison["plan"], comparison["point"], comparison["seed"]) != (state["plan"], point, seed):
                    raise ValueError("Final comparison differs from selected plan")
                for side in ("official", "research"):
                    branch = pair["branches"][side]
                    if (branch["verifiedThrough"] != "finish" or branch["receipt"] != comparison["finishes"][side]
                            or branch["metrics"] != comparison[side]):
                        raise ValueError("Final comparison differs from selected branch")
                official, research = comparison["official"], comparison["research"]
            elif row.get("routingPolicy", "baseline") == "baseline":
                pair = dict(point=point, seed=seed, baseline=row["comparison"])
                if row.get("sharedOfficialReadback"):
                    pair["shared"] = row["sharedOfficialReadback"]
                _, comparison = baseline_comparison(pair, root)
                official, research = comparison["official"], comparison["research"]
            else:
                raise ValueError("Unsupported verified routing policy")
            if set(official) != set(research):
                raise ValueError("Paired metrics have different fields")
            delta = {key: research[key] - value for key, value in official.items()}
            if delta != comparison["researchMinusOfficial"] or delta != row["researchMinusOfficial"]:
                raise ValueError("Paired differences disagree with the final metrics")
            public = dict(point=point, seed=seed, official=official, research=research,
                          researchMinusOfficial=delta, sourceSha256=row["comparison"]["sha256"])
            if 'bufferGrid' in row:
                public['bufferGridSha256'] = row['bufferGrid']['selectedGrid']['sha256']
            payload = (json.dumps(public, indent=2, allow_nan=False)+"\n").encode()
            report_digest = hashlib.sha256(payload).hexdigest()
            name = "web-paired-report-"+report_digest+".json"
            artifact = dict(file=name, sha256=report_digest, sizeBytes=len(payload))
            target = root/name
            if not target.is_file() or target.read_bytes() != payload:
                staged = Path(tmp)/name
                staged.write_bytes(payload)
                staged.replace(target)
            cached = [active.get((point, seed, side), {}) for side in ("official", "research")]
            reusable = all(entry.get("comparison") == artifact for entry in cached)
            if reusable:
                for entry in cached:
                    gds = entry["gds"]
                    if file_ref(root/gds["file"], root) != gds:
                        raise ValueError("Published GDS differs from catalog")
                    preview = entry["preview"]
                    path = root/preview["file"]
                    if not path.is_file() or file_ref(path, root) != preview:
                        reusable = False
            if reusable:
                for side in ("official", "research"):
                    indexed[point,seed,side] = active[point,seed,side]
                continue
            path = Path(tmp) / f"{point}-{seed}.json"
            path.write_text(json.dumps(pair))
            inputs.append((path, point, seed, artifact))
        if inputs:
            partial = publish_catalog([item[0] for item in inputs], root, previous=active)
            comparisons = {(point, seed): artifact for _, point, seed, artifact in inputs}
            for entry in json.loads(partial.read_text()):
                comparison = comparisons[entry["point"],entry["seed"]]
                if comparison is not None:
                    entry["comparison"] = comparison
                indexed[entry["point"],entry["seed"],entry["branch"]] = entry
    return indexed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-from-collection", type=Path, metavar="COLLECTION")
    parser.add_argument("--publish", nargs="+", type=Path, metavar="PAIR_READBACK")
    parser.add_argument("pair", type=Path, nargs="?")
    parser.add_argument("previews", type=Path, nargs="?")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2] / "evidence/acg-m02-architecture-doe-v1"
    if args.refresh_from_collection:
        import fcntl
        root = args.refresh_from_collection.resolve(strict=True).parent
        base = root/"web-layouts-base.sha256"
        with (root/"web-layout-refresh.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            results = json.loads((root/"admitted-pair-collection.json").read_text())["results"]
            print(refresh_completed_layouts(root, results, base_digest=base.read_text().strip()))
    elif args.publish and not (args.pair or args.previews):
        print(publish_catalog(args.publish, root))
    elif args.pair and args.previews and not args.publish:
        print(json.dumps(export(args.pair, args.previews, root), indent=2))
    else:
        parser.error("Supply --publish readbacks, or a readback and an existing preview directory")
