"""Synthetic waveform tests; no SPICE execution or eligibility claim."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import sequential_artifact_verifier_v2 as v
import sequential_direct as direct
import sequential_direct_events_v2 as producer
import test_sequential_direct_events_v2 as fixtures


class SharedAxisIntegrationTests(unittest.TestCase):
    def test_exact_matches_and_rejects_gap_and_nonfinite(self):
        trace={"time":[0.,.7,1.4,2.1,2.8],"a":[-1.,2.,3.,-4.,1.],"b":[0.,1.,-2.,3.,0.]}
        actual=v._integrate_columns(trace,["a","b"],[.2,2.5],.8)
        for name in ("a","b"):
            self.assertEqual(actual[name],producer.integrate(trace,name,[.2,2.5],.8))
        with self.assertRaises(ValueError): v._integrate_columns(trace,["a","b"],[.2,2.5],.6)
        trace["b"][2]=float("nan")
        with self.assertRaises(ValueError): v._integrate_columns(trace,["a","b"],[.2,2.5],.8)


class ArtifactVerifierTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.request=fixtures.request(self.root)
        self.c,self.inventory,ports=producer.validate_request(self.request)
        self.payload=copy.deepcopy(self.request["directRequest"])
        self.payload["circuit"]["orderedPorts"]=ports
        self.policy=self.request["eventPolicy"]
        self.meta=producer.point_meta(self.c,fixtures.point(self.c))
        self.step=self.payload["simulation"]["timeStepSeconds"]
        self.fixed={k:self.payload["bindings"][key]["sha256"] for k,key in (
            ("source","source"),("gds","gds"),("physicalPv","physicalPv"),
            ("pex","pex"),("models","modelClosure"),("simulator","simulator"))}
        self.fixed["configuration"]=producer.event_configuration_digest(self.request)
        self.simulator=self.payload["bindings"]["simulator"]["path"]
        self.make_files()

    def tearDown(self): self.tmp.cleanup()

    def ref(self,path): return direct.reference(path)

    def make_files(self, name="fake-process", run_id="test-run"):
        folder=self.root/name;folder.mkdir()
        plan=producer.event_plan(self.c,self.meta,self.payload["simulation"])
        trace=fixtures.synthetic(self.c,self.meta,plan,step=self.step)
        names=["time"]+["v(sd_"+r.lower()+")" for r in (*direct.input_roles(self.c),"Q")]+["i(vsup)","i(vret)"]+["i(vin_"+r.lower()+")" for r in direct.input_roles(self.c)]
        wave=folder/"waveform.dat"
        wave.write_text(" ".join(names)+"\n"+"".join(" ".join(format(trace[n][i],".17g") for n in names)+"\n" for i in range(len(trace["time"]))))
        trace=producer.read_wave(wave,self.c)
        deck=folder/"bench.cir"
        deck.write_text(producer.build_deck(self.payload,self.c,self.meta,plan,self.step))
        quiet=producer.quiet_baselines(trace,self.c,self.meta,plan,self.policy)
        quiet.update(runId=run_id,waveform=self.ref(wave))
        quiet_file=folder/"quiet.json";quiet_file.write_text(json.dumps(quiet))
        context,physical=producer.helper_inputs(self.c,self.meta,plan,trace,quiet,
            self.ref(quiet_file),self.ref(wave),self.fixed,
            self.request["sources"]["eventsProducer"]["sha256"],run_id)
        context_file=folder/"context.json";context_file.write_text(json.dumps(context))
        measured=producer.metrics.measure(self.meta["event"],context,physical)
        charges={}
        vals=dict(direct.PRECISION_PROBE)
        for col,name in [("i(vsup)","sd_charge_vsup")]+[
                ("i(vin_"+r.lower()+")","sd_charge_vin_"+r.lower()) for r in direct.input_roles(self.c)]:
            observed=direct.integrate(trace,col,plan["energyInterval"],self.c["stateWindowPolicy"]["maximumSampleGapSeconds"])
            vals[name]=observed
            charges[col]={"nativeCoulombs":observed,"waveformCoulombs":observed}
        block="\n"+"".join(k+" = "+format(value,".17e")+"\n" for k,value in vals.items())
        raw=folder/"raw.txt";raw.write_text(block)
        out=folder/"stdout";out.write_text("num_threads 1\nSD_MEAS_BEGIN"+block+"SD_MEAS_END\n")
        err=folder/"stderr";err.write_text("")
        process={"cwd":str(folder.resolve()),"processId":123,"processGroupId":123,
                 "argv":[str(Path(self.simulator).resolve()),"-b",str(deck)],
                 "exitCode":0,"timedOut":False,"cancelled":False,"launchError":None,
                 "stdout":self.ref(out),"stderr":self.ref(err)}
        m={"schemaVersion":producer.SCHEMA,"event":self.meta["event"],"context":context,
           "metrics":measured,"precisionCapability":direct.validate_precision(vals),
           "rawCharges":charges,"maximumTimeStepSeconds":self.step,"nativeProcess":process,
           "artifacts":{"deck":self.ref(deck),"waveform":self.ref(wave),
               "quietBaselines":self.ref(quiet_file),"rawMeasurement":self.ref(raw),
               "context":self.ref(context_file)},"contractSatisfied":False,"eligibleForFlow":False}
        self.measure=folder/"measurement.json";self.measure.write_text(json.dumps(m))
        self.m=m

    def call(self):
        return v.verify_run(self.c,self.meta,self.payload,self.policy,self.fixed,
                            self.request["sources"]["eventsProducer"]["sha256"],
                            self.simulator,self.ref(self.measure),{})

    def test_real_text_waveform_recomputed(self):
        r=self.call()
        self.assertEqual(r["metrics"],self.m["metrics"])
        self.assertFalse(r["metrics"]["eligibleForFlow"])

    def test_coarse_fine_recomputed_and_bound(self):
        coarse=self.call()
        self.step/=2
        self.make_files("fine-process", "independent-fine")
        fine=self.call()
        combined=producer.converge_runs(coarse,fine)
        self.assertEqual(combined["status"],"measured_timestep_convergence_only")
        self.assertFalse(combined["eligibleForFlow"])
        same=copy.deepcopy(fine)
        same["context"]["execution"]["runId"]=coarse["context"]["execution"]["runId"]
        with self.assertRaises(ValueError): producer.converge_runs(coarse,same)

    def test_complete_domain_replays_and_rejects_missing_point(self):
        rows={}
        base=self.step
        for index,(key,point) in enumerate(producer.points(self.c).items()):
            self.meta=producer.point_meta(self.c,point)
            self.step=base
            self.make_files("event-%s-coarse"%index,"coarse-%s"%index)
            coarse=self.call()
            self.step=base/2
            self.make_files("event-%s-fine"%index,"fine-%s"%index)
            fine=self.call()
            rows[key]=producer.converge_runs(coarse,fine)
        domain=producer.domain(self.c)
        config=self.root/"event-configuration.json"
        config.write_text(producer.contract.canonical(producer.event_configuration(self.request)))
        result={"eventConfiguration":self.ref(config),"contractSatisfied":False,"eligibleForFlow":False,"schemaVersion":producer.SCHEMA,"status":"event_domain_measured_not_qualified",
                "domain":domain,"domainSha256":producer.digest(domain),"measurements":rows}
        verified=v.verify(self.request,result)
        self.assertEqual(verified["eventArtifacts"],"VERIFIED_NUMERIC_INTEGRITY",verified)
        self.assertEqual(verified["eventPointCount"],12)
        self.assertFalse(verified["eligibleForFlow"])
        rows.pop(next(iter(rows)))
        self.assertEqual(v.verify(self.request,result)["eventArtifacts"],"UNVERIFIED")

    def test_tampered_waveform_and_context_fail(self):
        for name in ("waveform","context"):
            with self.subTest(name=name):
                path=Path(self.m["artifacts"][name]["path"])
                original=path.read_text();path.write_text(original+"\n")
                with self.assertRaises(ValueError): self.call()
                path.write_text(original)

    def test_context_misbinding_even_if_rehashed(self):
        c=copy.deepcopy(self.m["context"]);c["loadFarads"]*=2
        file=Path(self.m["artifacts"]["context"]["path"]);file.write_text(json.dumps(c))
        self.m["artifacts"]["context"]=self.ref(file)
        self.m["context"]=c
        self.measure.write_text(json.dumps(self.m))
        with self.assertRaisesRegex(ValueError,"context mismatch"): self.call()

    def test_process_record_misbinding_rejected(self):
        self.m["nativeProcess"]["cwd"] = str(self.root)
        self.measure.write_text(json.dumps(self.m))
        with self.assertRaisesRegex(ValueError,"execution record mismatch"):
            self.call()

    def test_stale_helper_hash_and_unsupported_result_fail_closed(self):
        req=copy.deepcopy(self.request);req["sources"]["eventMetrics"]["sha256"]="0"*64
        r=v.verify(req,{})
        self.assertEqual(r["eventArtifacts"],"UNVERIFIED")
        self.assertEqual(r["timingArtifacts"],"UNSUPPORTED")
        self.assertFalse(r["eligibleForFlow"])
        self.assertTrue(r["issues"])


if __name__=="__main__": unittest.main()
