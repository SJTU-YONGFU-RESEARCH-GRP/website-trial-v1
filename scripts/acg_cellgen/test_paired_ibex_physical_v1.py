"""Synthetic driver seams only; no native flow or admission proof."""
import json
from pathlib import Path
import pytest
import paired_ibex as driver
import paired_physical_flow_v1 as physical
from test_paired_physical_flow_v1 import (prepare, setup_case, isolated_supervisor,
    handoff_case, retained_synthetic_output)


def test_legacy_untouched_and_partial_policy_rejected(tmp_path):
    variables = {"unchanged": "value"}
    assert driver.prepare_physical({}, tmp_path, variables, tmp_path, {}) == (None, variables)
    for manifest in ({"commonPhysicalIntegration": {}}, {"physicalFlowIntegration": {}},
                     {"commonPhysicalIntegration": None, "physicalFlowIntegration": None}):
        with pytest.raises(ValueError, match="common pair"):
            driver.prepare_physical(manifest, tmp_path, variables, tmp_path, {})


def test_exact_entrypoint_and_common_policy(tmp_path):
    m, flow, support = setup_case(tmp_path / "baseline", site="research_site")
    report, variables = driver.prepare_physical(m, flow, {}, tmp_path / "new", support)
    assert report["stageOrder"] == ["synth", "cts", "post-cts-pdn", "finish"]
    assert variables["PLACE_SITE"] == "research_site"


@pytest.mark.parametrize("wrong_path", [False, True])
def test_helper_hash_and_import_identity(tmp_path, wrong_path):
    m, flow, support = setup_case(tmp_path / "fixture")
    ref = m["physicalFlowIntegration"]["helper"]
    if wrong_path:
        copy = tmp_path / "imposter.py"; copy.write_bytes(Path(ref["path"]).read_bytes())
        replacement = physical.reference(copy)
    else:
        replacement = dict(ref, sha256="0" * 64)
    m["physicalFlowIntegration"]["helper"] = replacement
    m["commonPhysicalIntegration"]["helper"] = replacement
    with pytest.raises(ValueError):
        driver.prepare_physical(m, flow, {}, tmp_path / "new", support)


def test_cts_handoff_retained_without_native_or_finish(tmp_path, monkeypatch):
    import pdn_landing_stage_v4 as stage
    monkeypatch.setattr(stage, "validate", lambda request: None)
    m, _, report, _ = prepare(tmp_path / "physical")
    results = tmp_path / "results"; results.mkdir()
    cts = results / "4_cts.odb"; cts.write_bytes(b"synthetic completed CTS")
    before = physical.reference(cts)
    driver.prepare_guarded_cts_handoff(m, report, results, tmp_path)
    handoff = json.loads((tmp_path / "post-cts-pdn/handoff.json").read_text())
    assert handoff["originOdb"] == before and physical.reference(cts) == before
    assert not Path(handoff["outputDir"]).exists()
    assert json.loads(Path(handoff["request"]["path"]).read_text())["timeoutSeconds"] == 1200


def test_missing_cts_and_changed_source_fail_before_request(tmp_path, monkeypatch):
    m, _, report, _ = prepare(tmp_path / "physical")
    results = tmp_path / "results"; results.mkdir()
    with pytest.raises((ValueError, FileNotFoundError)):
        driver.prepare_guarded_cts_handoff(m, report, results, tmp_path)
    (results / "4_cts.odb").write_bytes(b"synthetic CTS")
    Path(report["selectedLef"]["path"]).write_text("tampered")
    with pytest.raises(ValueError):
        driver.prepare_guarded_cts_handoff(m, report, results, tmp_path)
    assert not (tmp_path / "post-cts-pdn").exists()


def test_serialized_pdn_applied_is_not_finish_authority(tmp_path, monkeypatch):
    import pdn_landing_stage_v4 as stage
    monkeypatch.setattr(stage, "validate", lambda request: None)
    m, _, report, _ = prepare(tmp_path / "physical")
    report.update(pdnApplied=True, eligibleForFlow=True)
    results = tmp_path / "results"; results.mkdir()
    (results / "4_cts.odb").write_bytes(b"synthetic CTS")
    monkeypatch.setattr(physical, "require_post_cts_pdn", lambda report: None)
    handoff = driver.prepare_guarded_cts_handoff(m, report, results, tmp_path)
    assert not Path(handoff["outputDir"]).exists()
    assert physical.reference(results / "4_cts.odb") == handoff["originOdb"]


def test_execute_native_cts_handoff_precedes_finish(tmp_path, monkeypatch):
    import scan_ibex_inputs as inputs
    import support_role_integration_v1 as support
    flow = tmp_path / "flow"; flow.mkdir()
    refs = {}
    for key in ("DESIGN_CONFIG", "RCX_RULES", "SDC_FILE", "OPENROAD_EXE", "YOSYS_EXE"):
        path = tmp_path / key; path.write_text("synthetic input")
        refs[key] = physical.reference(path)
    library = tmp_path / "library"; library.write_text("synthetic library")
    selected = {key: str(library) for key in
                ("BC_LIB_FILES", "WC_LIB_FILES", "TC_LIB_FILES", "LIB_FILES", "SC_LEF", "GDS_FILES")}
    variables = dict(selected, **{k: v["path"] for k, v in refs.items()}, PWR_NETS_VOLTAGES="VDD 1.8")
    manifest = dict(schemaVersion="acg.paired-ibex-native.v1", branch="reference",
        planSha256="a"*64, timeoutSeconds=30, seed=0, platform="synthetic", designNickname="test",
        activity={}, renderedSdc=refs["SDC_FILE"], flowSource={}, flowInventory={},
        makeExecutable=refs["OPENROAD_EXE"], frozenInputs=refs, makeVariables=variables,
        selectedLibertySha256="b"*64, selectedLefSha256="b"*64, commonGdsSha256="b"*64,
        closureAudit=dict(customLibertyFiles=[{"sha256":"b"*64}], customLefFiles=[{"sha256":"b"*64}],
            customGdsFiles=[{"sha256":"b"*64}], resolvedConfig={k:[v] for k,v in selected.items()}))
    monkeypatch.setattr(driver, "prepare_activity", lambda m: ({"activity":0.1, "duty":0.5}, None))
    monkeypatch.setattr(driver, "configure_locked_python", lambda *args: None)
    monkeypatch.setattr(driver, "checked_snapshot", lambda *args: flow)
    monkeypatch.setattr(inputs, "audit", lambda m: {})
    monkeypatch.setattr(driver, "verify_resolved_make", lambda *args: dict(VERILOG_FILES=[str(library)],
        CORE_UTILIZATION=["30"], PLACE_DENSITY_LB_ADDON=["0.1"], PLACE_DENSITY=["0.60"]))
    monkeypatch.setattr(support, "prepare", lambda m,v,p: ({"supportMasters":[]},v))
    monkeypatch.setattr(support, "capture", lambda *args, **kwargs: {})
    monkeypatch.setattr(support, "require_native_qualification", lambda report: None)
    monkeypatch.setattr(support, "recheck", lambda report: None)
    events = []
    monkeypatch.setattr(driver, "prepare_physical", lambda m,f,v,w,s: ({"test":True},v))
    monkeypatch.setattr(physical, "recheck", lambda report: events.append("recheck"))
    monkeypatch.setattr(driver, "_run_make", lambda m,f,v,t,r: events.append(t) or "synthetic output")
    def stop_at_handoff(m, report, results, workdir):
        assert results == workdir / "work/results/synthetic/test/scan"
        events.append("handoff")
        raise ValueError("test PDN guard")
    monkeypatch.setattr(driver, "prepare_guarded_cts_handoff", stop_at_handoff)
    with pytest.raises(ValueError, match="test PDN guard"):
        driver.execute_native(manifest, tmp_path / "workdir")
    assert events == ["recheck","synth","recheck","recheck","cts","recheck","handoff"]
    assert not (tmp_path / "workdir/finish.log").exists()


@pytest.mark.parametrize('tamper', [False, True])
def test_atomic_publish_authenticates_and_preserves_snapshot(handoff_case,tmp_path,tamper):
    h,cts=handoff_case
    frozen=Path(h['sourceSnapshot']['path']).read_bytes()
    original=cts.read_bytes()
    execution=retained_synthetic_output(h,tmp_path)
    if tamper:
        (Path(h['outputDir'])/'candidate.odb').write_bytes(b'tampered')
        with pytest.raises(ValueError):driver.publish_cts_candidate(h,execution,cts)
        assert cts.read_bytes()==original
    else:
        assert driver.publish_cts_candidate(h,execution,cts)['action']=='reuse-verified-candidate'
        assert cts.read_bytes()==b'test-only PG candidate'
        assert driver.publish_cts_candidate(h,execution,cts)['action']=='reuse-verified-candidate'
    assert Path(h['sourceSnapshot']['path']).read_bytes()==frozen
    assert not list(cts.parent.glob('.pdn-*'))


def test_pdn_insufficient_deadline_never_launches(handoff_case,tmp_path):
    import time
    h,cts=handoff_case
    lease=tmp_path/'lease.json';lease.write_text('{}')
    with pytest.raises(TimeoutError,match='resource envelope'):
        driver.execute_cts_pdn(h,physical.reference(lease),cts.parent,tmp_path,time.monotonic()+600)
    assert not (tmp_path/'post-cts-pdn-execution').exists()


@pytest.mark.parametrize('status', [0, 1])
def test_exact_runner_invocation_and_failure_no_publish(handoff_case,tmp_path,monkeypatch,status):
    import time
    import pdn_landing_stage_runner_v4 as runner
    h,cts=handoff_case;original=cts.read_bytes()
    lease=tmp_path/'lease.json';lease.write_text('{}');lease_ref=physical.reference(lease)
    def fake_main(*args):
        assert args== (h['request']['path'],h['request']['sha256'],lease_ref['path'],lease_ref['sha256'],str(tmp_path/'post-cts-pdn-execution'))
        ref=retained_synthetic_output(h,tmp_path)
        Path(ref['path']).parent.rename(tmp_path/'post-cts-pdn-execution')
        return status
    monkeypatch.setattr(runner,'main',fake_main)
    if status:
        with pytest.raises(ValueError,match='stage failed'):
            driver.execute_cts_pdn(h,lease_ref,cts.parent,tmp_path,time.monotonic()+1600)
        assert cts.read_bytes()==original
    else:
        result=driver.execute_cts_pdn(h,lease_ref,cts.parent,tmp_path,time.monotonic()+1600)
        assert result['schedulingLease']==lease_ref
        assert result['publishedCheckpoint']==physical.reference(cts)
        assert cts.read_bytes()==b'test-only PG candidate'


@pytest.mark.parametrize('failure', [None, 'identity', 'cleanup'])
def test_final_audit_fresh_child_and_exact_identity(handoff_case,tmp_path,monkeypatch,failure):
    import sys,time
    from types import SimpleNamespace
    h,cts=handoff_case
    folder=tmp_path/'fresh-audit';folder.mkdir()
    final=folder/'6_final.odb';final.write_bytes(b'exact final bytes')
    req=physical._write_new(folder/'request.json',{'finalOdb':physical.reference(final)})
    script=folder/'audit.py';script.write_text('# synthetic child script')
    output=folder/'result.json'
    supervisor_ref=h['physical']['commonInput']['pdn']['supervisor']
    observed=[]
    def run(argv,log,process,bound,env):
        observed.append(argv)
        assert argv==[h['openroad']['path'],'-exit','-threads','1','-python',str(script)]
        assert 0<bound<=physical.PDN_POLICY['timeoutSeconds'] and env['OMP_NUM_THREADS']=='1'
        result={'schemaVersion':'acg.paired-final-pg-audit.v1','qualification':'geometry_only',
            'finalOdb':physical.reference(final),'nativeStageRequest':h['request']}
        if failure=='identity':result['finalOdb']['sha256']='0'*64
        output.write_text(json.dumps(result))
        return {'status':'COMPLETED','exitCode':0,'groupAbsent':failure!='cleanup'}
    monkeypatch.setitem(sys.modules,'supervisor',SimpleNamespace(__file__=supervisor_ref['path'],run=run))
    if failure:
        with pytest.raises(ValueError):driver.run_finished_pdn_audit(h,folder,script,output,req,time.monotonic()+700)
    else:
        assert driver.run_finished_pdn_audit(h,folder,script,output,req,time.monotonic()+700)==physical.reference(output)
    assert len(observed)==1
