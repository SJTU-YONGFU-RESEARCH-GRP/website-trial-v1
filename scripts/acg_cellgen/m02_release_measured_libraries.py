"""Continue from four measured latch coordinates through verified platform library exports."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import tempfile

from m02_7t_dff_catalog import load, read, ref
from m02_platform_environment import platform_env
from m02_prepare_four_coordinate_catalog import published_dffs
from m02_coordinate_library_inputs import check_reuse
from m02_verify_latch_publication import check

TOOLS = Path(__file__).resolve().parent
EVIDENCE = TOOLS.parents[1]/'evidence'
# The publication step acquires the high-pulse control if the archive lacks it.
ARCS = ('setup_D_rise','setup_D_fall','hold_D_rise','hold_D_fall','pulse_G_low')
POINTS = ('h7-v095','h7-v105','h9-v095','h9-v105')


def inputs(point, evidence):
    height, tag = int(point[1]),point[-3:]
    measurement = evidence/f'acg-m02-{height}t-latch-coordinate-v1'/tag
    model_root = evidence/f'acg-m02-{height}t-model-coordinate-v1'
    model = (model_root/'plateau-v2'/f'reset-segmented-release-v2-{tag}-result' if height == 7
             else model_root/f'reset-{tag}-result')/'request.json'
    charge = measurement/('capacitance-resumed' if height == 7 else 'capacitance')/'request.json'
    merged = measurement/'capacitance-merged'
    if not charge.with_name('result.json').is_file() and (merged/'result.json').is_file():
        charge = merged/'request.json'
    leakage = measurement/('leakage-independent' if height == 7 else 'leakage-independent-801ns')/'leakage.json'
    geometry = [] if height == 7 else ['--geometry-audit',measurement.parent/'geometry.json']
    required = [charge,charge.with_name('result.json'),model,leakage,measurement/'timing-crosscheck/result.json',
                *(measurement/'constraints'/arc/'result.json' for arc in ARCS),*geometry[1:]]
    args = [measurement,charge,model,'--height',str(height),'--leakage',leakage,*geometry]
    return args, [path for path in required if not path.is_file()]


def run(script, *args, env=None):
    command = ['node','--import','tsx'] if script.endswith('.mjs') else [sys.executable]
    if script.endswith('.mjs'):
        env = platform_env(env)
    if script in ('m02_ibex_synthesis_from_export.py','m02_confirm_async_widths.py'):
        # Electrical view replay needs LibCharX. The synthesis entry locks the native ORFS interpreter.
        command = [os.environ.get('M02_LIBCHARX_PYTHON') or str(Path.home()/'LibCharX/.venv/bin/python')]
    subprocess.run([*command,str(TOOLS/script),*map(str,args)],cwd=TOOLS.parents[1],env=env,check=True)


def next_attempt(root, name):
    return next(root/f'{name}-attempt-{i}' for i in range(1,10000) if not (root/f'{name}-attempt-{i}').exists())


def verified_publication(directory, point, catalog=None):
    proof = check(directory/'workflow', directory/'producer')
    height, tag = point.split('-')
    scale = {'v095':'0.95', 'v105':'1.05'}[tag]
    cell = f'ibex_latch_n_{height[1:]}t'
    request = ref((directory/'request.json').resolve())
    if (proof != read(directory/'published-check.json') or proof['cell'] != cell
            or proof['scale'] != float(scale) or proof['request'] != request['sha256']):
        raise ValueError('Publication does not match release coordinate '+point)
    if not proof.get('testedHighPulse'):
        raise ValueError('Archived latch lacks a verified isolation control at '+point+
                         '. Use a new release directory for current measurements.')
    if load(load(request)['capacitanceRequest']).get('powerStateReference')=='output-pin':
        from m02_read_latch_power import verify_publication
        power=verify_publication(directory,directory/'power-readback')
        if not power['accepted']:
            raise ValueError('Stored latch power does not reproduce the measured held states')
    if catalog is not None:
        entry, = [item for item in read(catalog/'experimental-catalog.json')['cells'] if item['id']==cell]
        selected = load(entry['config'])['charRuntime']['coordinateTemplates'][scale]
        if selected['sha256'] != request['sha256'] or load(selected) != read(directory/'request.json'):
            raise ValueError('Catalog selects a different latch publication at '+point)
    return proof


def publish(point, seed, root, evidence):
    args, missing = inputs(point, evidence)
    dest = root/point
    if (dest/'published-check.json').exists():
        verified_publication(dest,point)
        return dest
    if missing:
        print(point, 'awaiting', ', '.join(str(path.relative_to(evidence)) for path in missing),flush=True)
        return None
    # Use unique attempt paths: producer receipts contain absolute paths. Keep failed attempts for diagnosis.
    attempt = next_attempt(root, point)
    measurement,charge,model,*options = args
    run('m02_publish_latch_coordinate.py',seed,measurement,charge,model,attempt,*options)
    verified_publication(attempt,point)
    dest.symlink_to(attempt.name,target_is_directory=True)
    return dest


def construct(point,catalog,out,*,retry_blocked=False,read_progress=False):
    env = dict(os.environ,M02_LIBRARY_COORDINATE=point,M02_CATALOG_DIR=str(catalog.resolve()),
               M02_LIBRARY_OUT=str(out),M02_LIBRARY_EXPECT='constructed',M02_LIBRARY_EXPORT='1',M02_LIBRARY_KEEP_WORK='1')
    if read_progress:
        env['M02_VERIFY_QUEUE_ONLY']='1'
    if retry_blocked:
        env['M02_RETRY_BLOCKED_COORDINATE']='1'
    run('run-real-library-preparation.mjs',env=env)


def reusable_synthesis(root, point, library, measured_domain):
    prefix = point+'-ibex-attempt-'
    candidates = [(int(p.name[len(prefix):]),p) for p in root.glob(prefix+'*')
                  if p.name[len(prefix):].isdigit() and p.is_dir() and not p.is_symlink()]
    for _,folder in sorted(candidates,reverse=True):
        directory = os.open(folder,os.O_DIRECTORY)
        try:
            fcntl.flock(directory,fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f'Ibex synthesis attempt is still running: {folder}') from exc
        finally:
            os.close(directory)
        if not (folder/'inputs.json').is_file():
            continue
        recorded = read(folder/'inputs.json')
        if (recorded.get('pointId',recorded.get('coordinate')) != point or recorded.get('receipt') != ref(library/'receipt.json')
                or bool(recorded.get('bufferDomain')) != measured_domain):
            continue
        if (folder/'synthesis.json').is_file() or not any((folder/n).exists() for n in ('work','synth.log','locked-bin')):
            return folder
    return None


def check_delivered_views(inputs, delivered):
    expected = read(delivered)
    if (any(inputs[k]!=expected[k] for k in ('coordinate','receipt','conditions','cells'))
            or inputs['resolved']['SDC_FILE']!=expected['resolved']['SDC_FILE']
            or set(inputs['views'])!=set(expected['views'])):
        raise ValueError('Synthesis inputs differ from the delivered Ibex design')
    for name, original in expected['views'].items():
        current = inputs['views'][name]
        if name=='commonGds' and current!=original:
            from m02_placement_stream import fixed_seven_track, prepare
            library=Path(expected['receipt']['path']).parent
            if fixed_seven_track(library):
                placed=prepare(library)
                if original==placed['source'] and current==placed['stream']:
                    continue
        if (current['sha256']!=original['sha256'] or ref(Path(current['path']))!=current
                or ref(Path(original['path']))!=original):
            raise ValueError('Synthesis library view differs from delivery: '+name)


def verify_legacy_floorplan_constraints(database, constraints, inputs):
    """Regenerate the missing historical SDC binding from the frozen Ibex design."""
    request = read(EVIDENCE/'acg-m02-paired-real-run-v1/meta/reference-request.json')
    sdc, = inputs['resolved']['SDC_FILE']
    liberty, = inputs['resolved']['LIB_FILES']
    if (ref(Path(sdc))['sha256'] != request['renderedSdc']['sha256']
            or ref(Path(liberty)) != inputs['views']['liberty']):
        raise ValueError('Legacy floorplan timing inputs differ from the synthesis request')
    executable, = [v.split('=',1)[1] for v in inputs['command'] if v.startswith('OPENROAD_EXE=')]
    with tempfile.TemporaryDirectory() as temporary:
        output = Path(temporary)/'replayed.sdc'
        env = dict(os.environ, M02_LIB=liberty, M02_DB=str(database), M02_SDC=sdc, M02_OUT=str(output))
        script = ('read_liberty $::env(M02_LIB)\nread_db $::env(M02_DB)\n'
                  'read_sdc $::env(M02_SDC)\nwrite_sdc -no_timestamp $::env(M02_OUT)\n')
        subprocess.run([executable,'-no_init','-threads','1','-exit','/dev/stdin'], env=env,
                       input=script, text=True, check=True, capture_output=True, timeout=90)
        if output.read_bytes() != constraints.read_bytes():
            raise ValueError('Legacy floorplan timing constraints differ from native replay')


def verify_floorplan_artifacts(folder, point, synthesis, recorded):
    source = ref(synthesis/'synthesis.json')
    keys = ('coordinate', 'pointId', 'variables', 'admission')
    identity = {key: recorded[key] for key in keys if key in recorded}
    floorplan = read(folder/'floorplan.json')
    if ({key: floorplan[key] for key in keys if key in floorplan} != identity
            or floorplan['source'] != source):
        raise ValueError(f'Ibex floorplan bound to wrong synthesis at {point}')
    database = Path(read(synthesis/'synthesis.json')['database']['path']).with_name('2_floorplan.odb')
    constraints = database.with_name('2_1_floorplan.sdc')
    from m02_ibex_synthesis_from_export import FLOW
    expected = dict(database=database, pdn=folder/'pdn.tcl', referencePdn=FLOW/'platforms/sky130hd/pdn.tcl')
    if 'constraints' in floorplan:
        expected['constraints'] = constraints
    for key, path in expected.items():
        if ref(path) != floorplan[key]:
            raise ValueError(f'Ibex floorplan input or output drift at {point}: {key}')
    if 'constraints' not in floorplan:
        verify_legacy_floorplan_constraints(database, constraints, recorded)


def verified_floorplan(root, point, synthesis, recorded):
    layout = root/(point+'-floorplan')
    if layout.exists() or layout.is_symlink():
        verify_floorplan_artifacts(layout.resolve(strict=True),point,synthesis,recorded)
        return layout

    prefix = layout.name+'-attempt-'
    candidates = [(int(path.name[len(prefix):]), path) for path in root.glob(prefix+'*')
                  if path.name[len(prefix):].isdigit() and not path.is_symlink()
                  and (path/'floorplan.json').is_file()]
    for _, attempt in sorted(candidates, reverse=True):
        try:
            verify_floorplan_artifacts(attempt,point,synthesis,recorded)
        except (ValueError, OSError, KeyError, TypeError):
            continue
        break
    else:
        attempt = next_attempt(root, layout.name)
        run('m02_ibex_floorplan_from_export.py', synthesis.resolve(), attempt)
        verify_floorplan_artifacts(attempt,point,synthesis,recorded)
    layout.symlink_to(attempt.name, target_is_directory=True)
    return layout


def synthesize_point(root, point, library=None, measured_domain=False, *, delivered_inputs=None, expected_attempt=None):
    with (root/(point+'-ibex.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        library = (library or root/(point+'-library')).resolve(strict=True)
        dest = root/(point+'-ibex')
        if dest.exists():
            synthesis = dest.resolve()
        else:
            synthesis = reusable_synthesis(root,point,library,measured_domain)
        if expected_attempt is not None and (synthesis is None or ref(synthesis/'inputs.json') != expected_attempt):
            raise ValueError('Selected Ibex synthesis attempt differs from its prepared inputs')
        if not dest.exists():
            if synthesis is None and delivered_inputs:
                prepared = delivered_inputs.parent
                if delivered_inputs.resolve()!=(library.parent/'ibex/inputs.json').resolve():
                    raise ValueError('Delivered Ibex inputs belong to another work directory')
                if prepared.parent==root and ((prepared/'synthesis.json').is_file() or not any(
                        (prepared/name).exists() for name in ('work','synth.log','locked-bin'))):
                    synthesis = prepared
            options = ['--measured-buffer-domain'] if measured_domain else []
            if synthesis:
                options.append('--resume-prepared')
                if (synthesis/'synthesis.json').is_file():
                    options.append('--prepare-only')
            else:
                synthesis = next_attempt(root,point+'-ibex')
            if delivered_inputs:
                if '--resume-prepared' not in options:
                    run('m02_ibex_synthesis_from_export.py',library,synthesis,*options,'--prepare-only')
                    options.append('--resume-prepared')
                check_delivered_views(read(synthesis/'inputs.json'),delivered_inputs)
            run('m02_ibex_synthesis_from_export.py',library,synthesis,*options)
        result = read(synthesis/'synthesis.json')
        netlist, = (synthesis/'work/results').glob('*/*/m02/1_2_yosys.v')
        products = dict(netlist=netlist,database=netlist.with_name('1_synth.odb'),
                        streamInventory=synthesis/'stream-inventory.json',inputs=synthesis/'inputs.json',
                        log=synthesis/'synth.log')
        for key,path in products.items():
            if ref(path) != result[key]:
                raise ValueError(f'Ibex synthesis output drift at {point}: {key}')
        recorded = read(synthesis/'inputs.json')
        if delivered_inputs:
            check_delivered_views(recorded,delivered_inputs)
        if recorded.get('pointId',recorded['coordinate']) != point or recorded['receipt'] != ref(library/'receipt.json'):
            raise ValueError(f'Ibex synthesis bound to wrong library at {point}')
        from m02_ibex_synthesis_from_export import verify_backend_views
        if bool(recorded.get('bufferDomain')) != measured_domain:
            raise ValueError('Different backend Liberty domain policy at '+point)
        _, _, views = verify_backend_views(library, recorded)
        for key, path in views.items():
            if recorded['views'][key] != ref(path):
                raise ValueError(f'Ibex synthesis bound to wrong view at {point}: {key}')
        if not dest.exists():
            dest.symlink_to(synthesis.name,target_is_directory=True)
        layout = verified_floorplan(root, point, synthesis, recorded)
        return dict(inputs=ref(synthesis/'inputs.json'),synthesis=ref(synthesis/'synthesis.json'),
                    floorplan=ref(layout.resolve()/'floorplan.json'))


def verify_library(root,point,directory=None):
    dest = directory or root/(point+'-library')
    result = read(dest/'receipt.json')
    assembly = result['preparation']['assembly']
    manifest = read(dest/'export/library-manifest.json')
    equivalence = check_reuse(dest.resolve(),root/'combined/catalog',point)
    if (result['coordinate'] != point or result['preparation']['status'] != 'constructed' or len(set(manifest['requiredMasters'])) != 8
            or sorted(i['actualMaster'] for i in result['preparation']['items']) != sorted(manifest['requiredMasters'])
            or ref(dest/'export/library-manifest.json')['sha256'] != assembly['manifest']['sha256']):
        raise ValueError(f'Invalid constructed library at {point}')
    bindings = {name:manifest['outputs'][role] for name,role in [('merged.lib','liberty'),('merged.lef','lef'),('common.gds','commonGds'),('masters.json','masterList')]}
    bindings.update({'merged-library-manifest.json':manifest['libraryManifest'],'gds-manifest.json':manifest['gdsManifest']})
    for name,binding in bindings.items():
        if ref(dest/'export'/name)['sha256'] != binding['sha256']:
            raise ValueError(f'Export file differs at {point}: {name}')
    run('m02_archive_library_views.py',dest.resolve())
    (root/(point+'-catalog-binding.json')).write_text(json.dumps(equivalence,indent=2)+'\n')


def ensure_bootstrap(root, point, qualification_binding=None):
    library = (root/(point+'-library')).resolve(strict=True)
    binding = ref(qualification_binding.resolve(strict=True)) if qualification_binding else None
    name = point+'-bootstrap'+('-'+binding['sha256'] if binding else '')
    target = root/name
    with (root/(point+'-bootstrap.lock')).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        attempt = target if target.exists() else next_attempt(root,name)
        if attempt != target:
            run('m02-bootstrap-export.mjs',library,attempt,*(['--qualification-binding',binding['path']] if binding else []))
        record = read(attempt/'bootstrap.json')
        plan = record['bootstrap']
        if (record.get('qualificationBinding') != binding or record['point'] != point or record['receipt'] != ref(library/'receipt.json')
                or plan['status'] != 'constructed' or plan['eligible'] is not False):
            raise ValueError(f'Bootstrap does not match the research export at {point}')
        for role in ('manifest','candidateConfig','qualificationPlan','stagedPlan'):
            binding = plan[role]
            if ref(Path(binding['path'])) != binding:
                raise ValueError(f'Bootstrap {role} differs at {point}')
        if attempt != target:
            target.symlink_to(attempt.name,target_is_directory=True)


def prepared_catalog(root, identity, dffs, point):
    combined = (root/'combined').resolve(strict=True)
    catalog = combined/'catalog'
    if read(root/'source.json') != identity:
        raise ValueError('Existing release has different input sources')
    preflight = read(combined/'preflight.json')
    if (preflight['catalog'] != ref(catalog/'experimental-catalog.json') or
            preflight['recipe'] != ref(catalog/'recipe.json') or preflight['historicalReceipt'] != identity['loader']):
        raise ValueError('Preflight belongs to a different catalog, recipe or loader')
    for binding in [preflight['method'],*preflight['engines']]:
        if ref(Path(binding['path']))['sha256'] != binding['sha256']:
            raise ValueError('Platform preflight implementation changed')
    groups = preflight['groups']
    if (sorted(p for group in groups for p in group['coordinates']) != list(POINTS) or
            not all(g['ready'] and not g['issues'] for g in groups)):
        raise ValueError('Incomplete prepared catalog')
    verified_publication(root/point,point,catalog)
    published_dffs(dffs,catalog)
    return catalog


def continue_backend(root,point,args):
    backend = root/'measured-buffer-backend' if args.measured_buffer_domain else root
    backend.mkdir(exist_ok=True)
    with (backend/(point+'-backend.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        synthesize_point(backend,point,root/(point+'-library'),args.measured_buffer_domain)
        if args.paired_row_placement:
            physical = backend/(point+'-paired-physical')
            run('m02_ibex_finish_from_floorplan.py',(backend/(point+'-floorplan')).resolve(),physical,'--through-resize')
            pair = backend/(point+'-row-placement')
            if not pair.exists():
                attempt = next_attempt(backend,point+'-row-placement')
                run('m02_replay_paired_detail_place.py',backend,attempt,'--point',point)
                pair.symlink_to(attempt.name,target_is_directory=True)
            routing_args = []
            if args.via_in_pin_min_layer:
                for branch in ('official','research'):
                    if not (pair/branch/'cts.json').exists():
                        run('m02_finish_replayed_pair.py',pair.resolve(),'--branch',branch,'--through','cts')
                routing_args = ['--via-in-pin-min-layer',args.via_in_pin_min_layer]
            run('m02_finish_replayed_pair.py',pair.resolve(),*routing_args)
        elif args.finish_ibex:
            physical = backend/(point+'-paired-physical')
            run('m02_ibex_finish_from_floorplan.py',(backend/(point+'-floorplan')).resolve(),physical)
            run('m02_compare_finished_coordinate.py',physical)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('seed',type=Path)
    parser.add_argument('loader_receipt',type=Path)
    parser.add_argument('out',type=Path)
    parser.add_argument('--evidence',type=Path,default=EVIDENCE)
    parser.add_argument('--check-only',action='store_true')
    parser.add_argument('--wait',action='store_true',help='Publish each coordinate once its measurements arrive')
    parser.add_argument('--synthesize-ibex',action='store_true',help='Map frozen Ibex with every verified export, audit its GDS definitions and build its floorplan and power grid')
    parser.add_argument('--finish-ibex',action='store_true',help='Continue each verified floorplan through native placement, clocks, routing and final GDS checks')
    parser.add_argument('--paired-row-placement',action='store_true',help='Apply the same verified-row placement to both Ibex libraries, then finish and compare')
    parser.add_argument('--via-in-pin-min-layer',choices=['met2'],
                        help='Run both libraries with a matched pin-access layer after clock-tree verification')
    parser.add_argument('--measured-buffer-domain',action='store_true',help='Use measured buffer limits from synthesis onward in an isolated backend run')
    parser.add_argument('--resume-backend-point',choices=POINTS,help='Resume a verified single export independently of the remaining library builds')
    parser.add_argument('--qualification-binding',type=Path,help='Use the compatible qualification recipe from a platform binding when building web plans')
    parser.add_argument('--bootstrap-plans',action='store_true',help='Build web candidate and staged plans for each export')
    parser.add_argument('--build-point',choices=POINTS,help='Build one published point from its own catalog before other points finish')
    parser.add_argument('--latch-publication',type=Path,action='append',default=[],
                        help='Reuse an existing verified latch publication for its measured coordinate')
    parser.add_argument('--prepare-only',action='store_true',help='Stop after catalog merge and four-coordinate platform preflight')
    parser.add_argument('--dff-publication',type=Path,action='append',default=[],
                        help='Bind a verified DFF publication into the four-coordinate release (repeatable)')
    parser.add_argument('--reuse-export',type=Path,action='append',default=[],help='Previously constructed point export to validate against the final catalog')
    args = parser.parse_args()
    seed, loader, root, evidence = [p.resolve() for p in (args.seed,args.loader_receipt,args.out,args.evidence)]
    if args.via_in_pin_min_layer and not args.paired_row_placement:
        parser.error('--via-in-pin-min-layer requires --paired-row-placement')
    if args.qualification_binding and not args.bootstrap_plans:
        parser.error('--qualification-binding requires --bootstrap-plans')
    if args.check_only:
        pending = False
        for point in POINTS:
            _, missing = inputs(point,evidence)
            print(point,json.dumps([str(p.relative_to(evidence)) for p in missing]))
            pending |= bool(missing)
        return 2 if pending else 0
    if args.prepare_only and (args.build_point or args.resume_backend_point or args.reuse_export or
                              args.bootstrap_plans or args.finish_ibex or args.synthesize_ibex or args.paired_row_placement):
        parser.error('--prepare-only cannot be combined with build or backend actions')
    if args.latch_publication and (args.build_point or args.resume_backend_point):
        parser.error('--latch-publication applies to the four-coordinate release')
    root.mkdir(parents=True,exist_ok=True)
    identity = dict(catalog=ref(seed/'experimental-catalog.json'),recipe=ref(seed/'recipe.json'),loader=ref(loader),evidence=str(evidence))
    dffs = sorted(p.resolve(strict=True) for p in args.dff_publication)
    if not dffs and (args.resume_backend_point or args.build_point) and (root/'source.json').is_file():
        # Recover the exact prior publications when a prepared release is selected by directory.
        dffs = [Path(binding['path']).parent for binding in read(root/'source.json').get('dffPublications',[])]
    if dffs:
        identity['dffPublications'] = [ref(p/'published-check.json') for p in dffs]
    if args.resume_backend_point:
        if args.build_point or not (args.synthesize_ibex or args.finish_ibex or args.paired_row_placement):
            parser.error('--resume-backend-point requires one backend action')
        point = args.resume_backend_point
        prepared_catalog(root,identity,dffs,point)
        binding = root/(point+'-catalog-binding.json')
        if not binding.is_file() or read(binding) != check_reuse((root/(point+'-library')).resolve(),root/'combined/catalog',point):
            raise ValueError('No matching verified export in release')
        if args.bootstrap_plans:
            ensure_bootstrap(root, point,args.qualification_binding)
        continue_backend(root,point,args)
        return 0
    if args.build_point:
        point = args.build_point
        if (root/'combined').exists():
            with (root/'release.lock').open('a') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                catalog = prepared_catalog(root,identity,dffs,point)
                dest = root/(point+'-library')
                if len(args.reuse_export)>1:
                    parser.error('A single-point build accepts one reusable export')
                if args.reuse_export:
                    attempt = args.reuse_export[0].resolve(strict=True)
                    check_reuse(attempt,catalog,point)
                    if dest.exists() and dest.resolve()!=attempt:
                        raise ValueError('Release point already has a different export')
                elif not dest.exists():
                    attempt = next_attempt(root,point+'-library')
                    construct(point,catalog,attempt)
                if dest.exists():
                    verify_library(root,point)
                else:
                    verify_library(root,point,attempt)
                    dest.symlink_to(attempt,target_is_directory=True)
            if args.bootstrap_plans:
                ensure_bootstrap(root,point,args.qualification_binding)
            if args.synthesize_ibex or args.finish_ibex or args.paired_row_placement:
                continue_backend(root,point,args)
            return 0
        if args.reuse_export or args.bootstrap_plans or args.synthesize_ibex or args.finish_ibex or args.paired_row_placement:
            parser.error('Single-point export reuse and backend continuation require a prepared combined catalog')
        publication = (root/point).resolve(strict=True)
        catalog = publication/'catalog'
        verified_publication(publication,point,catalog)
        if dffs:
            from m02_bind_coordinate_templates import publish as bind
            selected = published_dffs(dffs)
            catalog = next_attempt(root,point+'-dff-catalog')
            bind(publication/'catalog',catalog,list(selected.values()))
            published_dffs(dffs,catalog)
        preflight = next_attempt(root,point+'-preflight')
        run('m02-current-catalog-preflight.mjs',catalog,loader,preflight)
        group, = [g for g in read(preflight)['groups'] if point in g['coordinates']]
        if any(row.get('coordinate') in (None,point) for row in group['issues']):
            raise ValueError('Preflight rejects this library point')
        with (root/(point+'-build.lock')).open('a') as point_lock:
            fcntl.flock(point_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            out = next_attempt(root,point+'-point-library')
            construct(point,catalog,out)
            print('Verified coordinate inputs for export',check_reuse(out,catalog,point),flush=True)
        return 0
    with (root/'release.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        identity_file = root/'source.json'
        if identity_file.exists() and read(identity_file) != identity:
            raise ValueError('Release directory belongs to different inputs')
        if not identity_file.exists():
            identity_file.write_text(json.dumps(identity,indent=2)+'\n')
        reused = set()
        for directory in args.latch_publication:
            directory = directory.resolve(strict=True)
            proof = read(directory/'published-check.json')
            point, = [p for p in POINTS if proof.get('cell')==f'ibex_latch_n_{p[1]}t'
                      and proof.get('scale')=={'095':0.95,'105':1.05}[p[-3:]]]
            verified_publication(directory,point)
            target = root/point
            if point in reused or (target.exists() and target.resolve()!=directory):
                raise ValueError('Conflicting latch publication for '+point)
            reused.add(point)
            if not target.exists():
                target.symlink_to(directory,target_is_directory=True)
        finished = {}
        while len(finished) < len(POINTS):
            for point in POINTS:
                if point not in finished:
                    publication = publish(point,seed,root,evidence)
                    if publication:
                        finished[point] = publication
            if len(finished) < len(POINTS):
                if not args.wait:
                    return 2
                time.sleep(60)
        publications = list(finished.values())
        combined = root/'combined'
        if not (combined/'preflight.json').exists():
            attempt = next_attempt(root, 'combined')
            run('m02_prepare_four_coordinate_catalog.py',seed,loader,attempt,*publications,
                *(arg for directory in dffs for arg in ('--dff-publication',directory)))
            combined.symlink_to(attempt.name,target_is_directory=True)
        for point, publication in finished.items():
            verified_publication(publication,point,combined/'catalog')
        published_dffs(dffs,combined/'catalog')
        groups = read(combined/'preflight.json')['groups']
        if not all(group['ready'] and not group['issues'] for group in groups) or sorted(p for group in groups for p in group['coordinates']) != list(POINTS):
            raise ValueError('Incomplete preflight for combined catalog')
        if args.prepare_only:
            return 0
        reuse = {}
        for directory in args.reuse_export:
            directory = directory.resolve(strict=True)
            if args.wait:
                deadline = time.monotonic()+30*60
                while not (directory/'export/gds-manifest.json').is_file():
                    receipt = directory/'receipt.json'
                    if receipt.is_file() and read(receipt)['preparation']['status'] != 'constructed':
                        raise ValueError(f'Point build failed: {receipt}')
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f'Missing export from point build: {directory}')
                    time.sleep(5)
            point = read(directory/'receipt.json')['coordinate']
            if point not in POINTS or point in reuse:
                raise ValueError('Invalid or duplicate reusable coordinate')
            reuse[point] = directory
        for point in POINTS:
            dest = root/(point+'-library')
            receipt = dest/'receipt.json'
            if not receipt.exists():
                if point in reuse:
                    attempt = reuse[point]
                    check_reuse(attempt,combined/'catalog',point)
                else:
                    attempt = next_attempt(root,point+'-library')
                    construct(point,combined/'catalog',attempt)
                dest.symlink_to(attempt,target_is_directory=True)
            verify_library(root,point)
            if args.bootstrap_plans:
                ensure_bootstrap(root, point,args.qualification_binding)
        run('m02_compare_threshold_exports.py',root,root/'threshold-export-comparison.json')
    if args.synthesize_ibex or args.finish_ibex or args.paired_row_placement:
        for point in POINTS:
            continue_backend(root,point,args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
