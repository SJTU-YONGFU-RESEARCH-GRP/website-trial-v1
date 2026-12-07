#!/usr/bin/env python3
"""Synthetic/stub tests only: no actual simulator or qualification evidence."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sequential_bridge_contract as contract
import sequential_direct as direct
import sequential_direct_events_v2 as events
import test_sequential_direct as fixture


def request(folder, kind="negative_latch"):
    return {"schemaVersion": events.SCHEMA,
            "directRequest": fixture.physical_payload(folder,kind),
            "sources": events.source_refs(),
            "eventPolicy": {"quietCurrentAbsoluteToleranceAmps": 1e-18,
                            "quietCurrentRelativeTolerance": .05,
                            "maximumPoints": 1000}}


def point(c, predicate=lambda e: True):
    return next(p for p in events.points(c).values() if predicate(p[0]))


def synthetic(c, meta, plan, step=1e-12, cap=3e-15, energy=2e-15, baseline=1e-9):
    """Analytic ideal event and triangular source pulses, not a transistor model."""
    center = plan["inputT50Seconds"]
    slew = plan["slewSeconds"]
    half = slew/.6/2
    n = math.ceil(plan["stopSeconds"]/step)
    times = sorted(set([i*plan["stopSeconds"]/n for i in range(n+1)]+[
        center-half,center,center+half,center+100e-12-half,
        center+100e-12,center+100e-12+half,
        *plan["beforeInterval"],*plan["afterInterval"],*plan["energyInterval"]]))
    before,after = meta["event"]["before"],meta["event"]["after"]
    vss,span = meta["condition"]["vssV"],meta["condition"]["vddV"]-meta["condition"]["vssV"]
    trace = {"time": times}
    def ramp(t,mid):
        return max(0,min(1,(t-(mid-half))/(2*half)))
    for role in before:
        trace["v(sd_"+role.lower()+")"] = [
            vss+span*(before[role]+(after[role]-before[role])*ramp(
                t,center+(100e-12 if role == "Q" else 0))) for t in times]
    def triangle(t):
        return max(0,1-abs(t-center)/half)/half
    pin = meta["event"]["input"]
    signed_charge = cap*span*(after[pin]-before[pin])
    for role in direct.input_roles(c):
        trace["i(vin_"+role.lower()+")"] = [
            -baseline-(signed_charge*triangle(t) if role == pin else 0) for t in times]
    external = meta["coordinates"][1]*span*span if before["Q"] == 0 and after["Q"] == 1 else 0
    trace["i(vsup)"] = [-2*baseline-(energy+external)/span*triangle(t) for t in times]
    trace["i(vret)"] = [37*baseline for _ in times]  # Must never enter energy.
    return trace


def measured(c,meta,plan,trace,policy,run_id="coarse",step=1e-12):
    quiet = events.quiet_baselines(trace,c,meta,plan,policy)
    wave_sha = events.digest({"trace":trace,"run":run_id})
    refs = {k:"a"*64 for k in ("source","gds","physicalPv","pex","models","configuration","simulator")}
    context,physical = events.helper_inputs(c,meta,plan,trace,quiet,
        {"sha256":events.digest(quiet)},{"sha256":wave_sha},refs,"b"*64,run_id)
    value = events.metrics.measure(meta["event"],context,physical)
    return {"event":meta["event"],"context":context,"trace":physical,"metrics":value,
            "maximumTimeStepSeconds":step,"artifact":{"path":"/test/"+run_id,"sha256":events.digest(value)}}


class SharedConfigurationTests(unittest.TestCase):
    def test_scientific_identity_excludes_both_entrypoint_closures(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=request(Path(tmp)); baseline=events.event_configuration_digest(r)
            other=copy.deepcopy(r)
            other['sources']={'independentProducer':{'path':'/independent/producer','sha256':'b'*64}}
            for name in ('directProducer','libcharxProducer'):
                other['directRequest']['bindings'][name]={'path':'/other/'+name,'sha256':'c'*64}
            other['eventPolicy']['maximumPoints']=999
            self.assertEqual(events.event_configuration_digest(other),baseline)
            for field in ('source','gds','physicalPv','pex','modelClosure','simulator'):
                changed=copy.deepcopy(r); changed['directRequest']['bindings'][field]['sha256']='0'*64
                self.assertNotEqual(events.event_configuration_digest(changed),baseline)
            for field in ('extractedNetlist','ngspiceStartup'):
                changed=copy.deepcopy(r); changed['directRequest'][field]['sha256']='0'*64
                self.assertNotEqual(events.event_configuration_digest(changed),baseline)
            for field in ('settleSeconds','windowSeconds','timeStepSeconds'):
                changed=copy.deepcopy(r); changed['directRequest']['simulation'][field]*=2
                self.assertNotEqual(events.event_configuration_digest(changed),baseline)
            changed=copy.deepcopy(r);changed['directRequest']['circuit']['spiceScale']='1u' if r['directRequest']['circuit']['spiceScale'] is None else None
            self.assertNotEqual(events.event_configuration_digest(changed),baseline)
            changed=copy.deepcopy(r);changed['eventPolicy']['quietCurrentAbsoluteToleranceAmps']*=2
            self.assertNotEqual(events.event_configuration_digest(changed),baseline)
            producer=events.EventProducer(r,Path(tmp)/'prepared')
            config=producer.configuration_ref
            self.assertEqual(config['sha256'],baseline)
            self.assertEqual(json.loads(Path(config['path']).read_text()),events.event_configuration(r))
            self.assertNotEqual(config['sha256'],events.digest(r))


class TimestampWindowTests(unittest.TestCase):
    def test_actual_ns_ps_window_roundoff_and_material_gap_rejection(self):
        # Independently recorded ns/ps arithmetic from the real latch proposal.
        start,end=7.008333333333334e-8,7.108333333333333e-8
        self.assertLess(end-start,1e-9)
        times=sorted(set([start+i*5e-12 for i in range(200)]+[end]))
        trace={"time":times,"v(sd_d)":[1.8]*len(times),
               "v(sd_g)":[0.]*len(times),"v(sd_q)":[1.8]*len(times)}
        c={"stateWindowPolicy":{"maximumSampleGapSeconds":5e-12,"minimumDurationSeconds":1e-9}}
        windows=events._logic_windows(trace,c,{"D":1,"G":0,"Q":1},[start,end],{"vddV":1.8,"vssV":0.})
        self.assertEqual(set(windows),{"D","G","Q"})
        current=dict(trace,current=[2.]*len(times))
        self.assertAlmostEqual(events.integrate(current,'current',[start,end],5e-12),2e-9,places=20)
        bad=copy.deepcopy(trace)
        for values in bad.values(): del values[100]
        with self.assertRaisesRegex(ValueError,'sample gap'):
            events._logic_windows(bad,c,{"D":1,"G":0,"Q":1},[start,end],{"vddV":1.8,"vssV":0.})
        with self.assertRaisesRegex(ValueError,'duration'):
            events._logic_windows(trace,c,{"D":1,"G":0,"Q":1},[start,end-1e-12],{"vddV":1.8,"vssV":0.})
        bad=copy.deepcopy(trace);bad['v(sd_q)'][100]=.9
        with self.assertRaisesRegex(ValueError,'logic'):
            events._logic_windows(bad,c,{"D":1,"G":0,"Q":1},[start,end],{"vddV":1.8,"vssV":0.})

    def test_no_global_mutation_and_numerical_dependency_is_bound(self):
        self.assertEqual(direct.sha(direct.__file__),'f622a7864e8b4fdb33261d391956008901f5664e618280d62238d5b38c21d5f7')
        self.assertIsNot(events.window_samples,direct.window_samples)
        self.assertEqual(events.source_refs()['timestampBounds'],direct.reference(events.timestamp_bounds.__file__))
        a,b=7.899583333334343e-8,7.900083333334343e-8
        self.assertGreater(b-a,5e-12)
        times=[a-5e-12,a,b,b+5e-12]
        samples=events.window_samples(times,[1.]*4,a,b,5e-12)
        self.assertEqual(samples[0],[a,1.])
        self.assertEqual(samples[-1],[b,1.])
        with self.assertRaises(ValueError):events.window_samples([True,1.,2.],[1.]*3,True,2.,1.)


class EventPlanTests(unittest.TestCase):
    def test_all_legal_kinds_and_polarities_have_physical_histories(self):
        count = 0
        for kind in contract.KINDS:
            for active in ([None] if kind == "negative_latch" else [0,1]):
                c = fixture.make_contract(kind,active)
                for p in events.points(c).values():
                    meta = events.point_meta(c,p)
                    plan = events.event_plan(c,meta,fixture.simulation(c))
                    for when in ("before","after"):
                        observed = fixture.state_at(c,plan,sum(plan[when+"Interval"])/2)
                        self.assertEqual(observed,meta["event"][when])
                    start,end = plan["energyInterval"]
                    self.assertLess(plan["beforeInterval"][0],start)
                    self.assertEqual(start,plan["beforeInterval"][1])
                    self.assertEqual(end,plan["afterInterval"][0])
                    self.assertLess(start,plan["inputT50Seconds"])
                    self.assertLess(plan["inputT50Seconds"],end)
                    transitions = [e for e in plan["events"] if start < e[0] < end]
                    self.assertEqual(len(transitions),1)
                    self.assertEqual(transitions[0][1],meta["event"]["input"])
                    count += 1
        self.assertEqual(count,156)  # latch12 + four FF-kind/polarity36 domains

    def test_forced_async_clock_data_events_and_latch_closing_hold_exist(self):
        for kind in ("rising_reset_dff","rising_set_dff"):
            c = fixture.make_contract(kind)
            ctrl = "R" if kind == "rising_reset_dff" else "S"
            forced = int(ctrl == "S")
            forced_events = [p[0] for p in events.points(c).values()
                             if p[0]["before"][ctrl] == 0 and p[0]["input"] in ("D","C")]
            self.assertEqual(len(forced_events),8)
            self.assertTrue(all(e["after"]["Q"] == forced and not e["outputToggle"]
                                for e in forced_events))
        c = fixture.make_contract()
        closing = [p[0] for p in events.points(c).values()
                   if p[0]["input"] == "G" and p[0]["after"]["G"] == 1]
        self.assertTrue(all(not e["outputToggle"] and e["before"]["Q"] == e["before"]["D"]
                            for e in closing))

    def test_deck_includes_actual_all_source_currents_and_no_initial_condition(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = request(tmp,"rising_set_dff")
            c,_,ports = events.validate_request(req)
            payload = copy.deepcopy(req["directRequest"])
            payload["circuit"]["orderedPorts"] = ports
            meta = events.point_meta(c,point(c))
            plan = events.event_plan(c,meta,payload["simulation"])
            deck = events.build_deck(payload,c,meta,plan,.5e-12)
            self.assertIn("VSUP sd_vdd sd_vss 1.799",deck)
            self.assertIn("VRET sd_vss 0 0.100",deck)
            self.assertNotIn(".ic ",deck.lower())
            self.assertNotIn(" uic",deck.lower())
            for role in ("D","C","S"):
                self.assertIn("VIN_"+role+" sd_"+role.lower()+" sd_vss PWL(",deck)
                self.assertIn("i(VIN_"+role+")",deck)
                self.assertIn("meas tran sd_charge_vin_"+role.lower(),deck)
            self.assertEqual(deck.count("SD_MEAS_BEGIN"),1)
            self.assertEqual(deck.count("SD_MEAS_END"),1)
            with self.assertRaisesRegex(ValueError,"timestep"):
                events.build_deck(payload,c,meta,plan,1e-9)


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.c = fixture.make_contract()
        self.sim = fixture.simulation(self.c)
        self.policy = {"quietCurrentAbsoluteToleranceAmps":1e-18,
                       "quietCurrentRelativeTolerance":.05,"maximumPoints":1000}

    def case(self,predicate=lambda e:True,**kw):
        meta = events.point_meta(self.c,point(self.c,predicate))
        plan = events.event_plan(self.c,meta,self.sim)
        return meta,plan,synthetic(self.c,meta,plan,**kw)

    def test_actual_signed_charge_and_energy_rise_fall_toggle_and_no_toggle(self):
        for predicate in [
            lambda e:e["input"] == "D" and e["after"]["D"] == 1 and e["outputToggle"],
            lambda e:e["input"] == "D" and e["after"]["D"] == 0 and e["outputToggle"],
            lambda e:e["input"] == "D" and not e["outputToggle"],
            lambda e:e["input"] == "G" and not e["outputToggle"]]:
            meta,plan,trace = self.case(predicate)
            record = measured(self.c,meta,plan,trace,self.policy)
            self.assertAlmostEqual(record["metrics"]["capacitanceFarads"]/3e-15,1,places=10)
            self.assertAlmostEqual(record["metrics"]["eventEnergyJoules"]/2e-15,1,places=10)
            self.assertFalse(record["metrics"]["eligibleForFlow"])

    def test_signed_negative_energy_preserved_not_clipped(self):
        meta,plan,trace = self.case(energy=-1e-15)
        record = measured(self.c,meta,plan,trace,self.policy)
        self.assertAlmostEqual(record["metrics"]["eventEnergyJoules"]/-1e-15,1,places=10)

    def test_vss_common_mode_and_vret_current_do_not_change_energy(self):
        meta,plan,trace = self.case(lambda e:e["outputToggle"] and e["after"]["Q"] == 1)
        a = measured(self.c,meta,plan,trace,self.policy)["metrics"]
        c = copy.deepcopy(self.c)
        c["conditions"][0]["vddV"] += .4
        c["conditions"][0]["vssV"] += .4
        m = events.point_meta(c,point(c,lambda e:e == meta["event"]))
        p = events.event_plan(c,m,self.sim)
        t = synthetic(c,m,p)
        t["i(vret)"] = [12345. for _ in t["time"]]
        b = measured(c,m,p,t,self.policy)["metrics"]
        self.assertAlmostEqual(a["eventEnergyJoules"]/b["eventEnergyJoules"],1,places=12)
        self.assertAlmostEqual(a["capacitanceFarads"]/b["capacitanceFarads"],1,places=12)
        self.assertGreater(a["conventionalLoadEnergyJoules"],0)

    def test_plateau_full_logic_glitch_and_sample_gap_fail_closed(self):
        meta,plan,trace = self.case()
        t0 = plan["beforeInterval"][0]
        idx = min(range(len(trace["time"])),key=lambda i:abs(trace["time"][i]-t0))
        for target in ("logic","current","nan","gap"):
            bad = copy.deepcopy(trace)
            if target == "logic":
                bad["v(sd_q)"][idx] = 1.9 if meta["event"]["before"]["Q"] == 0 else .1
            elif target == "current":
                bad["i(vsup)"][idx] = 1e-6
            elif target == "nan":
                bad["i(vsup)"][idx] = float("nan")
            else:
                for key in bad:
                    del bad[key][idx:idx+10]
            with self.subTest(target=target),self.assertRaises(ValueError):
                measured(self.c,meta,plan,bad,self.policy)

    def test_event_glitch_or_wrong_direction_rejected_by_physics_helper(self):
        meta,plan,trace = self.case(lambda e:e["outputToggle"])
        idx = min(range(len(trace["time"])),key=lambda i:abs(trace["time"][i]-plan["inputT50Seconds"]-50e-12))
        trace["v(sd_q)"][idx] = 1.0
        with self.assertRaises(ValueError):
            measured(self.c,meta,plan,trace,self.policy)

    def test_coarse_fine_real_baselines_can_differ_but_conditions_cannot(self):
        meta,plan,trace = self.case()
        coarse = measured(self.c,meta,plan,trace,self.policy,"coarse",1e-12)
        fine = measured(self.c,meta,plan,synthetic(self.c,meta,plan,step=.5e-12,baseline=1.01e-9),
                        self.policy,"fine",.5e-12)
        result = events.converge_runs(coarse,fine)
        self.assertEqual(len(set(result["quietBaselineReferences"])),2)
        self.assertFalse(result["contractSatisfied"])
        self.assertFalse(result["eligibleForFlow"])
        for mutation in ("reused","condition","topology","coarse_gap","metric","zero"):
            bad = copy.deepcopy(fine)
            if mutation == "reused":
                bad["context"]["execution"]["runId"] = "coarse"
            elif mutation == "condition":
                bad["context"]["pvt"]["temperatureC"] += 1
            elif mutation == "topology":
                bad["context"]["references"]["pex"] = "f"*64
            elif mutation == "coarse_gap":
                bad["trace"] = coarse["trace"]
            elif mutation == "metric":
                bad["trace"]["inputSourceAmps"] = [x*1.1 for x in bad["trace"]["inputSourceAmps"]]
            else:
                bad["trace"]["supplySourceAmps"] = [0. for x in bad["trace"]["supplySourceAmps"]]
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                events.converge_runs(coarse,bad)

    def test_exact_waveform_reader_rejects_omitted_alias_nan_and_disorder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"wave.dat"
            header = "time v(sd_d) v(sd_g) v(sd_q) i(vsup) i(vret) i(vin_d) i(vin_g)"
            body = "\n0 0 0 0 0 0 0 0\n1e-12 0 0 0 0 0 0 0\n2e-12 0 0 0 0 0 0 0\n"
            path.write_text(header+body)
            self.assertEqual(len(events.read_wave(path,self.c)["time"]),3)
            for text in [header.replace(" i(vin_d)","")+body,
                         header+body.replace("1e-12","nan"),
                         header+body.replace("2e-12","1e-12")]:
                path.write_text(text)
                with self.assertRaises(ValueError):
                    events.read_wave(path,self.c)


class ProcessBindingTests(unittest.TestCase):
    def test_prepare_has_complete_domain_and_no_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = request(tmp)
            producer = events.EventProducer(req,Path(tmp)/"out")
            with patch.object(direct,"run_child",side_effect=AssertionError("no native allowed")):
                result = producer.prepare()
            self.assertEqual(result["nativeInvocationCount"],0)
            self.assertEqual(len(result["points"]),12)
            self.assertFalse(result["eligibleForFlow"])
            for item in result["points"]:
                self.assertEqual(direct.sha(item["deck"]["path"]),item["deck"]["sha256"])
            Path(req["directRequest"]["models"]["entry"]["path"]).write_text("mutated")
            with self.assertRaises(ValueError):
                direct.revalidate(producer.inventory)

    def test_source_dependency_budget_and_policy_rejected(self):
        for mutation in ("metrics","producer","budget","bool","tolerance"):
            with tempfile.TemporaryDirectory() as tmp:
                req = request(tmp)
                if mutation in ("metrics","producer"):
                    req["sources"]["eventMetrics" if mutation == "metrics" else "eventsProducer"]["sha256"] = "a"*64
                elif mutation == "budget":
                    req["eventPolicy"]["maximumPoints"] = 1
                elif mutation == "bool":
                    req["eventPolicy"]["quietCurrentAbsoluteToleranceAmps"] = True
                else:
                    req["eventPolicy"]["quietCurrentRelativeTolerance"] = .051
                with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                    events.EventProducer(req,Path(tmp)/"out")

    def stub(self,producer,meta,corrupt=None):
        def run(argv,folder,env,timeout,cancel):
            self.assertEqual(env["NGSPICE_MEAS_PRECISION"],"17")
            self.assertEqual(env["OMP_NUM_THREADS"],"1")
            self.assertEqual(argv[0],str(Path(producer.payload["bindings"]["simulator"]["path"]).resolve()))
            plan = json.loads((folder/"plan.json").read_text())["plan"]
            trace = synthetic(producer.c,meta,plan)
            columns = ["time", *["v(sd_"+r.lower()+")" for r in (*direct.input_roles(producer.c),"Q")],
                       "i(vsup)","i(vret)", *["i(vin_"+r.lower()+")" for r in direct.input_roles(producer.c)]]
            with (folder/"waveform.dat").open("w") as out:
                out.write(" ".join(columns)+"\n")
                for row in zip(*(trace[k] for k in columns)):
                    out.write(" ".join(format(x,".17e") for x in row)+"\n")
            values = dict(direct.PRECISION_PROBE)
            for col,name in [("i(vsup)","sd_charge_vsup")]+[
                ("i(vin_"+r.lower()+")","sd_charge_vin_"+r.lower()) for r in direct.input_roles(producer.c)]:
                values[name] = direct.integrate(trace,col,plan["energyInterval"],
                            producer.c["stateWindowPolicy"]["maximumSampleGapSeconds"])
            text = " num_threads 1\nSD_MEAS_BEGIN\n"+"\n".join(k+" = "+format(v,".17e") for k,v in values.items())+"\nSD_MEAS_END\n"
            if corrupt == "precision":
                text = text.replace(format(values["sd_probe_tin"],".17e"),"2.000000e-09")
            elif corrupt == "integral":
                text = text.replace(format(values["sd_charge_vsup"],".17e"),"1.00000000000000000e-02")
            (folder/"stdout.log").write_text(text)
            (folder/"stderr.log").write_text("")
            return {"exitCode":0,"timedOut":False,"cancelled":False,
                    "stdout":direct.reference(folder/"stdout.log"),"stderr":direct.reference(folder/"stderr.log")}
        return run

    def test_stub_actual_producer_saves_bindings_raw_currents_and_revalidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = request(tmp)
            producer = events.EventProducer(req,Path(tmp)/"out")
            meta = events.point_meta(producer.c,point(producer.c))
            with patch.object(direct,"run_child",self.stub(producer,meta)):
                record = producer.once_event(meta,req["directRequest"]["simulation"]["timeStepSeconds"])
            saved = json.loads(Path(record["artifact"]["path"]).read_text())
            self.assertAlmostEqual(saved["metrics"]["capacitanceFarads"]/3e-15,1,places=10)
            self.assertTrue(saved["precisionCapability"]["passed"])
            self.assertFalse(saved["contractSatisfied"])
            self.assertEqual(len(producer.runs),1)
            direct.revalidate(producer.inventory)

    def test_bad_native_precision_integral_and_exit_never_fabricate_metric(self):
        for bad in ("precision","integral","exit"):
            with tempfile.TemporaryDirectory() as tmp:
                req = request(tmp)
                producer = events.EventProducer(req,Path(tmp)/"out")
                meta = events.point_meta(producer.c,point(producer.c))
                stub = self.stub(producer,meta,bad)
                if bad == "exit":
                    stub = lambda *a: {"exitCode":1,"timedOut":False,"cancelled":False}
                with self.subTest(bad=bad),patch.object(direct,"run_child",stub),self.assertRaises(ValueError):
                    producer.once_event(meta,.5e-12)
                self.assertFalse((Path(tmp)/"out/event-0000/measurement.json").exists())
                self.assertEqual(len(producer.runs),1)

    def test_failure_report_retains_attempt_and_false_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            req = request(tmp)
            producer = events.EventProducer(req,Path(tmp)/"out")
            with patch.object(direct,"run_child",return_value={
                "exitCode":1,"timedOut":False,"cancelled":False}),self.assertRaises(ValueError):
                producer.run_events()
            saved = json.loads((Path(tmp)/"out/result.json").read_text())
            self.assertEqual(saved["status"],"failed")
            self.assertEqual(saved["nativeInvocationCount"],1)
            self.assertFalse(saved["contractSatisfied"])
            self.assertFalse(saved["eligibleForFlow"])


if __name__ == "__main__":
    unittest.main()
