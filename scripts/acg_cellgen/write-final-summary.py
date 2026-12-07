import hashlib, json, os
repo = '/home/duhaochen/website-trial-v1'
v5 = '/home/duhaochen/AI-Core-Workshop/private-config/research-library-recipe-ibex-v5'
ev = os.path.join(repo, 'evidence/acg-m02-v5-interface-v1')

def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()

def ref(p):
    return {'path': p, 'sha256': sha(p), 'size': os.path.getsize(p)}

def refs(d, files):
    return [ref(os.path.join(d, f)) for f in files]

sources = [
    'server/modules/acgCellgen/cellClassSemantics.ts',
    'server/modules/acgCellgen/libraryRequirements.ts',
    'server/modules/acgCellgen/libraryPreparation.ts',
    'server/modules/acgCellgen/experimentalCatalog.ts',
    'server/modules/acgCellgen/researchLibraryPreflight.ts',

    'server/modules/acgCellgen/experimentalBootstrap.ts',
    'server/modules/acgCellgen/diagnosticBootstrap.ts',
    'server/modules/acgCellgen/diagnosticConfig.ts',
    'server/modules/acgCellgen/generationRuntime.ts',
    'server/modules/acgCellgen/nativePlan.ts',
    'server/modules/acgCellgen/sourceDerivativeGeneration.ts',
    'server/modules/acgCellgen/candidateWorkflowInputs.ts',
    'server/modules/acgCellgen/nativeExecution.ts',
    'server/modules/acgCellgen/charInputs.ts',
    'server/modules/acgCellgen/candidateAssembly.ts',
    'server/modules/acgCellgen/researchLibraryAssembly.ts',
    'server/modules/acgCellgen/pinLabelNormalization.ts',
    'server/modules/acgCellgen/latchChar.ts',
    'server/modules/acgCellgen/retainedLayoutGeneration.ts',
    'server/modules/acgCellgen/retainedLayoutConfig.ts',
    'server/modules/acgCellgen/retainedLayoutBootstrap.ts',
    'server/modules/acgCellgen/charRuntime.ts',
    'scripts/acg_cellgen/static_char.py',
    'scripts/acg_cellgen/test_static_char.py',
    'scripts/acg_cellgen/source_derivative.py',
    'scripts/acg_cellgen/run_source_derivative.py',
    'scripts/acg_cellgen/test_source_derivative.py',
    'scripts/acg_cellgen/verify-source-derivative-generation.mjs',
    'scripts/acg_cellgen/verify-derivative-pipeline.mjs',
    'scripts/acg_cellgen/verify-tie-library-admission.mjs',
    'scripts/acg_cellgen/run-real-tie-workflow.mjs',
    'scripts/acg_cellgen/run-real-library-preparation.mjs',
    'scripts/acg_cellgen/latch_producer.py',
    'scripts/acg_cellgen/build_latch_producer_request.py',
    'scripts/acg_cellgen/run-dff-pex.mjs',
    'scripts/acg_cellgen/dff_sequential_probe.py',
    'scripts/acg_cellgen/verify-latch-char-stage.mjs',
    'scripts/acg_cellgen/retained_layout_producer.py',
    'scripts/acg_cellgen/verify-latch-generation.mjs',
    'scripts/acg_cellgen/run-real-latch-workflow.mjs',
    'scripts/validate-m2-automation.mjs',
]
tests = [
    'test/modules/acg-cell-class-semantics.test.ts',
    'test/modules/acg-library-requirements-v3.test.ts',
    'test/modules/acg-library-preparation-v3.test.ts',
    'test/modules/acg-research-recipe-preflight-v3.test.ts',
    'test/modules/acg-experimental-catalog.test.ts',
    'test/modules/acg-source-derivative-generation.test.ts',
    'test/modules/acg-cellgen-derivative-generation.test.ts',
    'test/modules/acg-candidate-assembly-lef-site.test.ts',
    'test/modules/acg-pin-label-normalization.test.ts',
    'test/modules/acg-latch-char.test.ts',
    'test/modules/acg-retained-layout.test.ts',
    'test/modules/acg-retained-layout-catalog.test.ts',
    'test/modules/acg-retained-layout-admission.test.ts',
    'test/modules/acg-native-plan-latch.test.ts',
]
fixtures = [
    'test/fixtures/acg-cell-class-semantics/conb_1.lib',
    'test/fixtures/acg-cell-class-semantics/dfrtp_1.lib',
    'test/fixtures/acg-cell-class-semantics/dlxtn_1.lib',
]
docs = ['docs/acg-m02-v5-cell-classes.md', 'docs/acg-cellgen-status.md']
v5_files = [
    'experimental-catalog.json', 'required-masters-7t.json', 'required-masters-9t.json',
    'recipe.json', 'derivation.json', 'loader-check.json', 'readiness.json',
    'prepare-research-catalog-v5.mjs', 'derivative/tie-source-derivative-request.json',
    'derived/derived-layer-map.json', '9t-tiehi/diagnostic-config.json', '9t-tielo/diagnostic-config.json',
    '9t-tiehi/native-profile.json', '9t-tielo/native-profile.json',
    '7t-inv/diagnostic-config.json', '7t-nand2/diagnostic-config.json', '7t-buffer/diagnostic-config.json',
    '9t-latch_n/diagnostic-config.json', '9t-latch_n/layout-generation-request.json',
    '9t-latch_n/retained-layout-config.json', '9t-latch_n/layout-profile.json', '9t-latch_n/latch-char-template.json', '9t-latch_n/latch-lef-netlist.sp',
    '9t-inv/diagnostic-config.json', '9t-nand2/diagnostic-config.json', '9t-buffer/diagnostic-config.json',
    'runtime/observed-char-runtime-v1/inventory.json',
]
ev_files = ['receipt.json', 'bootstrap-retained-guard.json', 'v5-loader-check.json', 'v5-readiness.json']
derivative_ev = os.path.join(repo, 'evidence/acg-m02-source-derivative-v1')
derivative_files = ['receipt.json', 'output/geometry-result.json', 'request.json',
                    'output/research_tiehi_inv_v1/generation-evidence.json',
                    'output/research_tielo_inv_v1/generation-evidence.json',
                    'output/research_tiehi_inv_v1/generation-verification.json',
                    'output/research_tielo_inv_v1/generation-verification.json']
pipeline_ev = os.path.join(repo, 'evidence/acg-m02-derivative-pipeline-v1')
admission_ev = os.path.join(repo, 'evidence/acg-m02-tie-library-admission-v1')
workflow_ev = os.path.join(repo, 'evidence/acg-m02-real-platform-workflow-v1')
library_ev = os.path.join(repo, 'evidence/acg-m02-real-library-preparation-two-ties-v1')
native_inv_ev = os.path.join(repo, 'evidence/acg-m02-real-native-inv-preparation-v1')
three_cell_ev = os.path.join(repo, 'evidence/acg-m02-real-library-preparation-three-cells-v1')
three_cell = json.load(open(os.path.join(three_cell_ev, 'receipt.json')))
five_cells = json.load(open(os.path.join(repo, 'evidence/acg-m02-real-mixed-latch-library-v1/receipt.json')))
five_cells_ev = os.path.join(repo, 'evidence/acg-m02-real-mixed-latch-library-v1')
latch_ev = os.path.join(repo, 'evidence/acg-m02-latch-producer-v1')
dff_reset_ev = os.path.join(repo, 'evidence/acg-m02-dff-reset-pex-v1')
dff_set_ev = os.path.join(repo, 'evidence/acg-m02-dff-set-pex-v1')
dff_reset = json.load(open(os.path.join(dff_reset_ev, 'receipt.json')))
dff_set = json.load(open(os.path.join(dff_set_ev, 'receipt.json')))
dff_probe_ev = os.path.join(repo, 'evidence/acg-m02-dff-sequential-probe-v1')
dff_probe = json.load(open(os.path.join(dff_probe_ev, 'wip-note.json')))
dff_assessment = json.load(open(os.path.join(dff_probe_ev, 'source-architecture-assessment.json')))
latch_char_ev = os.path.join(repo, 'evidence/acg-m02-latch-char-stage-v1')
latch_char = json.load(open(os.path.join(latch_char_ev, 'receipt.json')))
latch_gen_ev = os.path.join(repo, 'evidence/acg-m02-latch-generation-v1')
latch_wf_ev = os.path.join(repo, 'evidence/acg-m02-real-latch-workflow-v1')
latch_wf = json.load(open(os.path.join(latch_wf_ev, 'receipt.json')))
latch_lib_ev = os.path.join(repo, 'evidence/acg-m02-real-latch-library-v1')
tiehi7_ev = os.path.join(repo, 'evidence/acg-m02-real-7t-tiehi-workflow-v1')
tielo7_ev = os.path.join(repo, 'evidence/acg-m02-real-7t-tielo-workflow-v1')
tiehi7 = json.load(open(os.path.join(tiehi7_ev, 'receipt.json')))
tielo7 = json.load(open(os.path.join(tielo7_ev, 'receipt.json')))
mem_ev = os.path.join(repo, 'evidence/acg-m02-autocell-memory-v1')
acc_ev = os.path.join(repo, 'evidence/acg-m02-acceptance-v1')
latch_lib = json.load(open(os.path.join(latch_lib_ev, 'receipt.json')))
latch = json.load(open(os.path.join(latch_ev, 'receipt.json')))
native_inv = json.load(open(os.path.join(native_inv_ev, 'receipt.json')))
blocked_ev = os.path.join(repo, 'evidence/acg-m02-real-library-blocked-unavailable-v1')
blocked = json.load(open(os.path.join(blocked_ev, 'receipt.json')))
five_cells_ev = os.path.join(repo, 'evidence/acg-m02-real-mixed-latch-library-v1')
latch_ev = os.path.join(repo, 'evidence/acg-m02-latch-producer-v1')
dff_reset_ev = os.path.join(repo, 'evidence/acg-m02-dff-reset-pex-v1')
dff_set_ev = os.path.join(repo, 'evidence/acg-m02-dff-set-pex-v1')
dff_reset = json.load(open(os.path.join(dff_reset_ev, 'receipt.json')))
dff_set = json.load(open(os.path.join(dff_set_ev, 'receipt.json')))
dff_probe_ev = os.path.join(repo, 'evidence/acg-m02-dff-sequential-probe-v1')
dff_probe = json.load(open(os.path.join(dff_probe_ev, 'wip-note.json')))
dff_assessment = json.load(open(os.path.join(dff_probe_ev, 'source-architecture-assessment.json')))
latch_char_ev = os.path.join(repo, 'evidence/acg-m02-latch-char-stage-v1')
latch_char = json.load(open(os.path.join(latch_char_ev, 'receipt.json')))
latch_gen_ev = os.path.join(repo, 'evidence/acg-m02-latch-generation-v1')
latch_wf_ev = os.path.join(repo, 'evidence/acg-m02-real-latch-workflow-v1')
latch_wf = json.load(open(os.path.join(latch_wf_ev, 'receipt.json')))
latch_lib_ev = os.path.join(repo, 'evidence/acg-m02-real-latch-library-v1')
tiehi7_ev = os.path.join(repo, 'evidence/acg-m02-real-7t-tiehi-workflow-v1')
tielo7_ev = os.path.join(repo, 'evidence/acg-m02-real-7t-tielo-workflow-v1')
tiehi7 = json.load(open(os.path.join(tiehi7_ev, 'receipt.json')))
tielo7 = json.load(open(os.path.join(tielo7_ev, 'receipt.json')))
mem_ev = os.path.join(repo, 'evidence/acg-m02-autocell-memory-v1')
acc_ev = os.path.join(repo, 'evidence/acg-m02-acceptance-v1')
latch_lib = json.load(open(os.path.join(latch_lib_ev, 'receipt.json')))
latch = json.load(open(os.path.join(latch_ev, 'receipt.json')))
five_cells = json.load(open(os.path.join(five_cells_ev, 'receipt.json')))
buf_ev = os.path.join(repo, 'evidence/acg-m02-real-native-buf-preparation-v1')
buf = json.load(open(os.path.join(buf_ev, 'receipt.json')))
real_library = json.load(open(os.path.join(library_ev, 'receipt.json')))
real_workflow = json.load(open(os.path.join(workflow_ev, 'receipt.json')))
admission = json.load(open(os.path.join(admission_ev, 'receipt.json')))
pipeline_files = ['index.json', 'README.md', 'receipt.json', 'experimental-catalog.json',
                  'merged-diagnostic-config.json', 'tielo/receipt.json']
web = '/home/duhaochen/AI-Core-Workshop/evidence/acg-m02-v5-web-demo-v1'
web_files = ['RECEIPT.md', 'v5-web-demo-readiness.png', 'v5-web-demo-cell-architecture.png',
             'candidate-options.json', 'v5-readiness-summary.json', 'config-integrity.txt']

pipeline_index = json.load(open(os.path.join(pipeline_ev, 'index.json')))
tiehi_receipt = json.load(open(os.path.join(pipeline_ev, 'receipt.json')))
tielo_receipt = json.load(open(os.path.join(pipeline_ev, 'tielo/receipt.json')))
catalog_ev = os.path.join(repo, 'evidence/acg-m02-catalog-preflight-v2')

def pipeline_stage(receipt, stage):
    entry = receipt['stages'][stage]
    return entry

summary = {
    'schemaVersion': 'acg.m02-v5-final-summary.v29',
    'date': '2026-11-22',
    'scope': 'host-fixtures-loaders-browser-readiness-real-generation-source-and-real-five-stage-native-pipeline',
    'native': 'NOT_RUN',
    'nativeExecuted': 'real platform-planned five-stage native pipeline for both tie cells (source-derivative generate -> model-variant -> LEF -> PV PASS -> PEX + static characterization accepted); real source-derivative producer runs; no MR synthesis campaign, Ibex, qualification or PPA',
    'nativeQualified': False,
    'wholeChipAcceptance': 'NOT_EVALUATED',
    'libraryRunnable': False,
    'libraryEligible': False,
    'dispatchableNewClassEntriesAt9T': 2,
    'realPlatformWorkflowStatus': 'awaiting-qualification',
    'realLibraryPreparationStatus': 'constructed',
    'realMixedLibraryStatus': 'constructed',
    'realMixedLibraryStatus': 'constructed',
    'preflightIssueCount': 28,
    'delivered': {
        'cellClassSemantics.v1': '8 required functions in 4 classes with fail-closed Liberty semantics, verified on real official single-cell blocks',
        'libraryRequirements.v3': '8 functions; v2 byte-compatible; dispatch to verifyResearchCell; all evidence bindings preserved',
        'experimentalCatalog.v3': '4 char categories plus native-derivative generation source; retained config schema; source-derivative binding; producer cross-binding',
        'sourceDerivativeGenerationPlan': 'sourceDerivativeGeneration.ts validates bindings, freezes inputs, builds the single frozen derivative step, parses outputs (generation-evidence, routed manifest, generation-verification) and exposes generation/generation-verification/gds artifacts',
        'workflowWiring': 'generationRuntime derivative branch; nativePlan derivative generate step; diagnosticBootstrap derivative input preparation; candidateWorkflowInputs derivative provenance+verification admission; libraryPreparation/bootstrap dispatch; native profiles bound in recipe',
        'nativeDerivativeV5': 'TIEHI/TIELO 9T are native-derivative catalogue entries with real merged diagnostic configs (KLayout image, repo LEF writer, derived cut-aware layer map, static char runtime) and route to real platform stages',
        'staticTieProducer': 'static_char.py real two-kernel static leakage characterization + constant Liberty',
        'webDemo': 'isolated real instance with real login; API and UI show the 28 remaining gaps; 9T ties absent, 7T ties and DFF/LATCH present; 0 page errors; live service untouched',
    },
    'verification': {
        'focusedVitest': {'files': 22, 'tests': 138, 'failed': 0},
        'm2ShortAcceptance': {'files': 40, 'typescriptTests': 263, 'pythonTests': 38, 'result': 'PASS', 'native': 'NOT_RUN'},
        'typecheck': {'server': 0, 'client': 0},
        'v5LoaderCheck': {'result': 'LOADER_PASS', 'catalogCells': 16,
                          'bySource': {'native-mr': 6, 'native-derivative': 2, 'retained-derivative': 3, 'retained-input': 5},
                          'preflightIssueCount': 28,
                          'perCoordinate': {'h7-v095': 8, 'h7-v105': 8, 'h9-v095': 6, 'h9-v105': 6},
                          'newClassDispatchableAtH9': ['tiehi', 'tielo'],
                          'flags': {'activated': False, 'runnable': False, 'eligible': False, 'nativeExecuted': False}},
        'sourceDerivativeReproduction': {'image': 'sha256:412b8b51f1d635cea96e970e50e5c72a5bd3047c23ff71c64de68b5cd57bdfe4',
                                          'tiehiLeqEqualsRetained': True, 'tieloLeqEqualsRetained': True,
                                          'tiehiRecordDigestEqualsRetained': True, 'tieloRecordDigestEqualsRetained': True,
                                          'tests': {'run': 3, 'failed': 0}},
        'platformFiveStagePipeline': {
            'script': pipeline_index.get('pipelineScript'),
            'catalogSha256': pipeline_index.get('catalog', {}).get('sha256'),
            'scope': pipeline_index.get('scope'),
            'tiehi': {
                'ok': tiehi_receipt.get('ok'),
                'generate': {k: pipeline_stage(tiehi_receipt, 'generate')[k] for k in ('exitCode', 'elapsedSeconds')},
                'modelVariant': {k: pipeline_stage(tiehi_receipt, 'modelVariant')[k] for k in ('exitCode', 'elapsedSeconds')},
                'lef': {'exitCode': tiehi_receipt['stages']['lef']['attempts'][0]['exitCode'],
                        'elapsedSeconds': tiehi_receipt['stages']['lef']['attempts'][0]['elapsedSeconds'],
                        'retainedLefMatch': tiehi_receipt['stages']['lef']['attempts'][0]['checks']['retainedLefMatch']},
                'pv': {'exitCode': pipeline_stage(tiehi_receipt, 'pv')['exitCode'],
                       'elapsedSeconds': pipeline_stage(tiehi_receipt, 'pv')['elapsedSeconds'],
                       'pass': pipeline_stage(tiehi_receipt, 'pv')['summary']['pass'],
                       'overallStatus': pipeline_stage(tiehi_receipt, 'pv')['summary']['overall_status'],
                       'drcDecks': pipeline_stage(tiehi_receipt, 'pv')['summary']['drc']['decks'],
                       'lvsPass': pipeline_stage(tiehi_receipt, 'pv')['summary']['lvs']['pass'],
                       'ports': pipeline_stage(tiehi_receipt, 'pv')['summary']['lvs']['expected']},
                'char': {'exitCode': pipeline_stage(tiehi_receipt, 'char')['exitCode'],
                         'elapsedSeconds': pipeline_stage(tiehi_receipt, 'char')['elapsedSeconds'],
                         'charPassed': pipeline_stage(tiehi_receipt, 'char')['charPassed'],
                         'result': pipeline_stage(tiehi_receipt, 'char')['result']},
                'conclusion': tiehi_receipt.get('conclusion'),
            },
            'tielo': {
                'ok': tielo_receipt.get('ok'),
                'pvPass': tielo_receipt['stages']['pv']['summary']['pass'],
                'pvPorts': tielo_receipt['stages']['pv']['summary']['lvs']['expected'],
                'charPassed': tielo_receipt['stages']['char']['charPassed'],
                'charResult': tielo_receipt['stages']['char']['result'],
                'conclusion': tielo_receipt.get('conclusion'),
            },
        },
        'realLibraryPreparation': {'status': real_library['preparation']['status'], 'elapsedSeconds': round(real_library['preparation']['elapsedSeconds'], 1), 'catalogSha256': real_library['catalog']['sha256'], 'referenceLiberty': real_library['referenceLiberty'], 'items': [{'master': item['master'], 'status': item['status'], 'actualMaster': item['actualMaster'], 'childWorkflowStatus': item['childWorkflowStatus'], 'bindingMaster': (item['binding'] or {}).get('masterName')} for item in real_library['preparation']['items']], 'assembly': real_library['preparation']['assembly']},
        'dffSequentialProbe': {'status': dff_probe['status'], 'scope': dff_probe['scope'], 'resolved': dff_probe.get('resolved'), 'next': dff_probe['next']},
        'dffSourceAssessment': dff_assessment,
        'dffPex': {'cells': [{'cell': dff_reset['cell'], 'exitCode': dff_reset['execution']['exitCode'], 'elapsedSeconds': round(dff_reset['execution']['elapsedSeconds'], 1), 'evidenceStatus': (dff_reset.get('extraction') or {}).get('status'), 'scope': (dff_reset.get('extraction') or {}).get('extractionScope'), 'extracted': dff_reset['outputs']['extracted']}, {'cell': dff_set['cell'], 'exitCode': dff_set['execution']['exitCode'], 'elapsedSeconds': round(dff_set['execution']['elapsedSeconds'], 1), 'evidenceStatus': (dff_set.get('extraction') or {}).get('status'), 'scope': (dff_set.get('extraction') or {}).get('extractionScope'), 'extracted': dff_set['outputs']['extracted']}]},
        'real7tTiehiWorkflow': {'cell': tiehi7['cell'], 'status': tiehi7['workflow']['status'], 'elapsedSeconds': tiehi7['workflow']['elapsedSeconds'], 'stages': [{'kind': s['kind'], 'status': s['status']} for s in tiehi7['workflow']['stages']]},
        'real7tTieloWorkflow': {'cell': tielo7['cell'], 'status': tielo7['workflow']['status'], 'elapsedSeconds': tielo7['workflow']['elapsedSeconds'], 'stages': [{'kind': s['kind'], 'status': s['status']} for s in tielo7['workflow']['stages']]},
        'autocellMemorySafety': {'evidence': ref(os.path.join(mem_ev, 'manifest.json')), 'incident': 'river restarted 2026-11-23 20:37 CST during autocell generation; no previous-boot kernel journal retained; unsafe parallel/uncapped/--cgroups=disabled runs identified; platform pods now enforce memory/pids limits and autocell_guard.sh serializes/watches runs'},
        'm02Acceptance': {'statusJson': ref(os.path.join(acc_ev, 'status.json')), 'verdict': 'NOT_PASSED'},
        'realLatchLibrary': {'cell': latch_lib['cell'], 'status': latch_lib['preparation']['status'], 'items': [{'master': i['master'], 'status': i['status']} for i in latch_lib['preparation']['items']], 'assembly': latch_lib.get('assembly'), 'evidence': ref(os.path.join(latch_lib_ev, 'receipt.json'))},
        'realLatchWorkflow': {'cell': latch_wf['cell'], 'status': latch_wf['workflow']['status'], 'elapsedSeconds': latch_wf['workflow']['elapsedSeconds'], 'stages': [{'kind': s['kind'], 'status': s['status']} for s in latch_wf['workflow']['stages']], 'evidence': ref(os.path.join(latch_wf_ev, 'receipt.json'))},
        'latchGeneration': {'cell': 'ibex_latch_n_9t', 'producer': ref('scripts/acg_cellgen/retained_layout_producer.py'), 'request': ref(v5 + '/9t-latch_n/layout-generation-request.json'), 'artifacts': {'generation': ref(latch_gen_ev + '/research_hierarchical_latch.lvs1_manifest.json'), 'generation-verification': ref(latch_gen_ev + '/research_hierarchical_latch.verification.json'), 'gds': ref(latch_gen_ev + '/research_hierarchical_latch.gds')}, 'verifiedByteStable': True},
        'latchCharStage': {'records': latch_char['declared']['records'], 'liberty': latch_char['declared']['liberty'], 'manifest': latch_char['declared']['manifest'], 'elapsedSeconds': round(latch_char['execution']['elapsedSeconds'], 1), 'producer': latch_char['producer'], 'request': latch_char['request'], 'limitations': latch_char['declared']['limitations'], 'declared': latch_char['declared']['declared']},
        'latchProducer': {'records': latch['verification']['records'], 'libertySha256': latch['outputs']['liberty']['sha256'], 'libertyEqualsV5BoundLiberty': latch['verification']['libertyEqualsV5BoundLiberty'], 'resultDataEqualsPriorScopedAssembly': latch['verification']['resultDataEqualsPriorScopedAssembly'], 'producer': latch['producer'], 'limitations': latch['limitations']},
        'realMixedLibrary': {'status': five_cells['preparation']['status'], 'elapsedSeconds': round(five_cells['preparation']['elapsedSeconds'], 1), 'catalogSha256': five_cells['catalog']['sha256'], 'items': [{'master': item['master'], 'status': item['status'], 'actualMaster': item['actualMaster'], 'childWorkflowStatus': item['childWorkflowStatus'], 'bindingMaster': (item['binding'] or {}).get('masterName')} for item in five_cells['preparation']['items']], 'assembly': five_cells['preparation']['assembly']},
        'realMixedClassLibrary': {'status': three_cell['preparation']['status'], 'elapsedSeconds': round(three_cell['preparation']['elapsedSeconds'], 1), 'catalogSha256': three_cell['catalog']['sha256'], 'items': [{'master': item['master'], 'status': item['status'], 'actualMaster': item['actualMaster'], 'childWorkflowStatus': item['childWorkflowStatus'], 'bindingMaster': (item['binding'] or {}).get('masterName')} for item in three_cell['preparation']['items']], 'assembly': three_cell['preparation']['assembly'], 'assemblyDiagnostics': (three_cell.get('diagnostics') or {}).get('assemblyError')},
        'realNativeMrLibrary': {'status': native_inv['preparation']['status'], 'elapsedSeconds': round(native_inv['preparation']['elapsedSeconds'], 1), 'catalogSha256': native_inv['catalog']['sha256'], 'items': [{'master': item['master'], 'status': item['status'], 'actualMaster': item['actualMaster'], 'childWorkflowStatus': item['childWorkflowStatus'], 'bindingMaster': (item['binding'] or {}).get('masterName'), 'stages': [{'kind': stage['kind'], 'status': stage['status']} for stage in item['childStages']]} for item in native_inv['preparation']['items']], 'assembly': native_inv['preparation']['assembly']},
        'realLibraryBlocked': {'status': blocked['preparation']['status'], 'elapsedSeconds': round(blocked['preparation']['elapsedSeconds'], 1), 'items': [{'master': item['master'], 'status': item['status'], 'issue': item['issue'], 'childWorkflowId': item['childWorkflowId']} for item in blocked['preparation']['items']]},
        'realNativeMrPvFindings': {'buf': {'status': buf['preparation']['items'][0]['status'], 'stages': [{'kind': stage['kind'], 'status': stage['status'], 'errorCode': stage['errorCode'], 'errorMessage': stage['errorMessage']} for stage in buf['preparation']['items'][0]['childStages']]}, 'nand2InFiveCellRun': [{'master': item['master'], 'status': item['status'], 'issue': item['issue'], 'stages': [{'kind': stage['kind'], 'status': stage['status'], 'errorCode': stage['errorCode']} for stage in item.get('childStages', [])]} for item in five_cells['preparation']['items'] if item['master'] == 'nand2']},
        'realPlatformWorkflow': {'workflowStatus': real_workflow['workflow']['status'], 'elapsedSeconds': round(real_workflow['workflow']['elapsedSeconds'], 1), 'catalogSha256': real_workflow['catalog']['sha256'], 'configSha256': real_workflow['configSha256'], 'stages': [{'kind': s['kind'], 'status': s['status'], 'job': s['job']['status'], 'parserId': s['result']['parserId'] if s['result'] else None, 'artifacts': [{'role': a['role'], 'sha256': a['sha256']} for a in s['artifacts']]} for s in real_workflow['workflow']['stages']], 'artifactChecksPassed': all(c['match'] for c in real_workflow['artifactChecks']), 'artifactCheckCount': len(real_workflow['artifactChecks'])},
        'tieLibraryAdmission': {'cases': [{'cell': c['cell'], 'accepted': c['characterization']['accepted'], 'code': c['characterization']['code'], 'maxRelativeDifference': c['characterization']['maxRelativeDifference'], 'liberty': c['assembly']['liberty'], 'lef': c['assembly']['lef'], 'readback': c['libertyReadback']} for c in admission['cases']], 'officialReferenceLiberty': admission['officialReferenceLiberty'], 'admissionFunctions': admission['admissionFunctions']},
        'webDemo': {'capturedCatalog': 'd5b3e116df80009071d3624b6b1c6f3f5ef9f9c579bc8deb8dc09381bf86ef0a',
                    'issueCount': 28, 'uiMatchesApi': True, 'validationPassed': True},
    },
    'sources': refs(repo, sources),
    'tests': refs(repo, tests),
    'fixtures': refs(repo, fixtures),
    'docs': refs(repo, docs),
    'v5Configuration': refs(v5, v5_files),
    'evidence': refs(ev, ev_files),
    'sourceDerivativeEvidence': refs(derivative_ev, derivative_files),
    'platformPipelineEvidence': refs(pipeline_ev, pipeline_files),
    'realPlatformWorkflowEvidence': refs(workflow_ev, ['receipt.json']),
    'realMixedLibraryEvidence': refs(five_cells_ev, ['receipt.json']),
    'realLatchLibraryEvidence': refs(latch_lib_ev, ['receipt.json']),
    'real7tTiehiWorkflowEvidence': refs(tiehi7_ev, ['receipt.json']),
    'real7tTieloWorkflowEvidence': refs(tielo7_ev, ['receipt.json']),
    'autocellMemoryEvidence': refs(mem_ev, ['manifest.json', 'README.md']),
    'm02AcceptanceEvidence': refs(acc_ev, ['status.json', 'status.md']),
    'real9tDffResetWorkflowEvidence': refs(os.path.join(repo, 'evidence/acg-m02-real-9t-dff-reset-workflow-v1'), ['receipt.json']),
    'real9tDffSetWorkflowEvidence': refs(os.path.join(repo, 'evidence/acg-m02-real-9t-dff-set-workflow-v1'), ['receipt.json']),
    'dffFallbackPhysicalEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dff-fallback-physical-v1'), ['handoff.json']),
    'dffFallbackPhysicalSetEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dff-fallback-physical-set-v1'), ['handoff.json']),
    'dffSeqcharSetEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dff-seqchar-set-v1'), ['receipt.json', 'handoff.json']),
    'researchLibraryAbcEvidence': refs(os.path.join(repo, 'evidence/acg-m02-research-library-abc-v1'), ['manifest.json', 'README.md', 'abc/abc-readlib-6cell.log']),
    'researchLibraryAbc8CellEvidence': refs(os.path.join(repo, 'evidence/acg-m02-research-library-abc-8cell-v1'), ['manifest.json', 'README.md', 'abc/abc-readlib-8cell.log', 'synth/yosys-synth.log']),
    'dualLibrarySynthesisEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dual-synth-v1'), ['manifest.json', 'README.md', 'summary.json', 'research-stat.log', 'reference-stat.log']),
    'researchBranchPpaEvidence': refs(os.path.join(repo, 'evidence/acg-m02-research-branch-ppa-v1'), ['README.md', 'handoff.json', 'blocked.json', 'metrics/kpi.json']),
    'webAutoLibraryLiveEvidence': refs('/home/duhaochen/AI-Core-Workshop/evidence/acg-m02-web-m2-demo-v1/auto-library-live', ['validation.json', 'assembly-manifest.json', 'README.md']),
    'compactResearchLibraryEvidence': refs(os.path.join(repo, 'evidence/acg-m02-research-library-compact-v1'), ['manifest.json', 'README.md', 'receipt.json']),
    'coarseSiteLibraryEvidence': refs(os.path.join(repo, 'evidence/acg-m02-research-library-coarse-site-v1'), ['handoff.json', 'README.md']),
    'coarseSite092Evidence': refs(os.path.join(repo, 'evidence/acg-m02-research-library-coarse-site-092-v1'), ['handoff.json', 'README.md']),
    'counterFlowEvidence': refs(os.path.join(repo, 'evidence/acg-m02-counter-flow-v1'), ['README.md', 'handoff.json']),
    'ibexSingleCoordinateEvidence': refs(os.path.join(repo, 'evidence/acg-m02-ibex-single-coordinate-v1'), ['README.md', 'handoff.json']),
    'ibexFeasibilityEvidence': refs(os.path.join(repo, 'evidence/acg-m02-ibex-real-char-feasibility-v1'), ['README.md', 'handoff.json', 'feasibility.json']),
    'cellPinOntrackEvidence': refs(os.path.join(repo, 'evidence/acg-m02-cell-pin-ontrack-v1'), ['handoff.json', 'README.md']),
    'compactDffResetPhysicalEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dff-compact-reset-v1'), ['handoff.json', 'README.md']),
    'compactDffResetSeqcharEvidence': refs(os.path.join(repo, 'evidence/acg-m02-dff-seqchar-compact-reset-v1'), ['receipt.json', 'handoff.json']),
    'compactDffResetWorkflowEvidence': refs(os.path.join(repo, 'evidence/acg-m02-real-9t-dff-reset-compact-workflow-v1'), ['receipt.json']),
    'researchLibraryPreparationApiEvidence': [ref(os.path.join(repo, 'server/modules/acgCellgen/researchLibraryPreparationRoutes.ts')), ref(os.path.join(repo, 'test/modules/acg-research-library-preparation-api.test.ts'))],
    'sevenTNand2RepairEvidence': refs(os.path.join(repo, 'evidence/acg-m02-7t-nand2-repair-v1'), ['blocked.json', 'README.md']),
    'sevenTNand2RetryEvidence': refs(os.path.join(repo, 'evidence/acg-m02-7t-nand2-retry-v1'), ['README.md']),
    'sevenTLatchV2Evidence': refs(os.path.join(repo, 'evidence/acg-m02-7t-latch-v2'), ['handoff.json', 'blocked.json']),
    'webAutoLibraryEvidence': refs('/home/duhaochen/AI-Core-Workshop/evidence/acg-m02-web-m2-demo-v1', ['SHA256SUMS.txt', 'auto-library/README.md']),
    'realLatchWorkflowEvidence': refs(latch_wf_ev, ['receipt.json']),
    'latchGenerationEvidence': refs(latch_gen_ev, ['research_hierarchical_latch.lvs1_manifest.json', 'research_hierarchical_latch.verification.json', 'research_hierarchical_latch.gds']),
    'latchCharStageEvidence': refs(latch_char_ev, ['receipt.json', 'result.json', 'candidate.lib', 'manifest.json', 'declared-result.json']),
    'latchProducerEvidence': refs(latch_ev, ['receipt.json', 'request.json', 'output/manifest.json', 'output/result.json', 'output/candidate.lib']),
    'dffSequentialProbeEvidence': refs(dff_probe_ev, ['wip-note.json', 'source-architecture-assessment.json', 'functional-check/schematic-functional.cir', 'functional-check/schematic-functional.trace']),
    'dffPexEvidence': refs(dff_reset_ev, ['receipt.json', 'extraction-evidence.json', 'extracted.rc.spice', 'kpex-technology-inventory.json']) + refs(dff_set_ev, ['receipt.json', 'extraction-evidence.json', 'extracted.rc.spice']),
    'realLibraryPreparationEvidence': refs(three_cell_ev, ['receipt.json', 'three-cell-diagnostics/assembly-diagnostics.json', 'liberty-headers/inv-characterized.lib', 'liberty-headers/tiehi-characterized.lib', 'liberty-headers/inv-header.txt', 'liberty-headers/tiehi-header.txt']) + refs(library_ev, ['receipt.json']) + refs(os.path.join(repo, 'evidence/acg-m02-real-library-preparation-v1'), ['receipt.json']) + refs(native_inv_ev, ['receipt.json']) + refs(blocked_ev, ['receipt.json', 'manifest.json']) + refs(five_cells_ev, ['receipt.json']) + refs(buf_ev, ['receipt.json', 'raw-pv/pv_summary.json', 'raw-pv/lvs.log', 'raw-pv/drc-coverage.json']),
    'tieLibraryAdmissionEvidence': refs(admission_ev, ['receipt.json', 'tiehi-assembly/tiehi-library/merged.lib', 'tiehi-assembly/tiehi-library/merged.lef', 'tiehi-assembly/tiehi-library/manifest.json', 'tielo-assembly/tielo-library/merged.lib', 'tielo-assembly/tielo-library/merged.lef', 'tielo-assembly/tielo-library/manifest.json']),
    'catalogPreflightEvidence': refs(catalog_ev, ['README.md', 'v5-loader-check.json']) if os.path.isdir(catalog_ev) else [],
    'webEvidence': refs(web, web_files),
    'gaps': [
        'A real SIX-cell mixed research library now CONSTRUCTS with the declared latch alongside INV/NAND2/BUF/TIEHI/TIELO (Liberty context compatibility rejects colliding declarations, drops candidate-only generic declarations, and the declared latch requirement keeps its censored limitations). The real latch library preparation now CONSTRUCTS a research library from the real five-stage latch workflow (0.25nm-DBU declared layout artifact, real LEF/PV, declared latch characterization) with a declared-latch requirement admission that keeps its censored limitations. Library preparation now dispatches the retained-layout LATCH_N cell and the preflight is down to 24 honest issues (h9 latch_n issue-free); the real latch library run resolves candidate inputs and then fails honestly at GDS assembly because the declared latch GDS is 1 nm DBU while the shared assembler needs an authoritative 0.25 nm input — no constructed latch library yet. The real latch five-stage workflow now PASSES end-to-end (declared retained-layout generation, model-variant, LEF via the original composite map+boundary, real PV, declared latch characterization) reaching awaiting-qualification in a real SQLite/worker run. The real latch workflow fixed three genuine LEF contract gaps from real tool stderr (routed manifest technology + terminals, PININFO-annotated real netlist) and now fails honestly at the external-composite boundary contract (selected normalized GDS vs the boundary that binds the pre-normalization GDS). The retained-layout cell is now executable by the production coordinator through a dedicated diagnostic instance: the first real latch workflow run completed generation and model-variant and failed honestly at LEF (real non-zero tool exit), with PV/characterization skipped. The transparent-latch characterization runtime branch now exists in code (single declared latch plan step, frozen request binding, declared-result parser, characterization/liberty artifacts) with plan tests. The retained-layout cell now has a full diagnostic RUNTIME configuration (declared layout profile + shared stage toolchain/image/char bindings) accepted by the new loader and catalog identity builder; bootstrap/dispatch wiring remains. Candidate admission now covers the retained-layout generation evidence (non-native declared manifest + verification audits) and the declared latch characterization result (declared/accepted/PASS, bound Liberty, censoring disclosure). The v5 catalog now carries a real retained-layout source for LATCH_N 9T (layoutGeneration producer/request bound and authenticated by the real loader) and the preflight treats retained-layout in its retained branch (28 config-level issues restored, h9 latch reports generation-source-missing + producer-not-integrated with the bound declared producer detail); library dispatch remains pending. The LATCH_N declared-retained generation source is now real and platform-parsed (authenticated netlist/GDS/LEF/LEF-evidence/PV/PEX/extraction sources, declared non-native generation manifest + verification, GDS artifact), and its characterization stage is platform-side: a deterministic parser validates the versioned latch producer output (44 real-measurement records, Liberty byte-identical to the v5 binding), enforces hash bindings and the censoring/qualification disclosures, and emits a declared acg.latch-char-result.v1; the runtime plan/catalog binding remains. DFF_RESET/DFF_SET cannot be characterized on their selected physical source: the v5 config netlists are byte-identical to the ff-composed-architecture-v1 cross-inhibited experimental netlists, whose own documents state they are not validated edge-triggered flip-flops and record a pulse counterexample; real ngspice stimulus corroborates the non-DFF behaviour. The DFF gap is therefore at the source-architecture level and no DFF timing/leakage/setup-hold/Liberty value is published. A versioned LATCH_N producer (declared assembly of real prior-session latch measurements) authenticates every input, reproduces the bound scoped Liberty byte-identically (44 records) and passes its contract tests; platform wiring of latch_n as a dispatchable retained-layout source remains. Real KPEX parasitic-RC extraction now succeeds for both composed 9T DFF cells (extraction evidence PASS, parasitic-rc scope), closing the documented DFF PEX gap, but sequential characterization and full Liberty for DFF are still missing and no platform generation source exists yet. Real platform LibraryPreparation constructs a five-cell research library (INV, NAND2, BUF native-mr + TIEHI/TIELO native-derivative: five real workflows executed, bindings matched, Liberty/LEF/GDS assembled) after pin-label normalization removed non-port labels from multi-stage native-MR layouts, a controlled Liberty-context subset rule and largest-context bootstrap selection. The three stateful classes (DFF_RESET/DFF_SET/LATCH_N) still have no generation/characterization producer; candidate qualification checks, Ibex, PPA and scientific acceptance have not been executed.',
        'No integrated sequentialProducer or latchProducer; DFF_RESET/DFF_SET also lack PEX on the selected normalized GDS and a full Liberty.',
        'LATCH_N high-pulse / transparency-window threshold remains unknown (censored at 400 ps).',
        'No 7T selected physical source exists for any of the five classes.',
        'No MR synthesis campaign, paired Ibex, qualification, PPA or scientific conclusion was executed or claimed.',
    ],
}
out = os.path.join(ev, 'final-summary.json')
open(out, 'w').write(json.dumps(summary, indent=2) + '\n')
print('wrote', out, sha(out))
