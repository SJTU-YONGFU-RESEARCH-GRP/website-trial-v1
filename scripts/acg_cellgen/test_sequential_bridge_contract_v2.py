"""Synthetic declarations only: these tests never qualify an artifact."""
import copy
import unittest
import sequential_bridge_contract as v1
import sequential_bridge_contract_v2 as v2
import sequential_event_metrics_v2 as ev
from test_sequential_bridge_contract import contract, fixture, reference


def setup():
    base, bindings, a, b = fixture(contract("negative_latch"))
    c = v2.make_contract(base)
    bindings["configuration"] = reference("configuration")
    bindings["directEventProducer"] = reference("direct-event-producer")
    bindings["libcharxEventProducer"] = reference("independent-event-producer")
    expected = v2.expected_metrics(c)
    for r in (a,b):
        r["contractSha256"] = v1.digest(c)
        r["bindingsSha256"] = v1.digest(bindings)
        r["metrics"] = {k:r["metrics"][k] for k in expected["base"]}
        r["eventMetrics"] = {}
    def execution(run, producer, waveform):
        record={"runId":run,"producerSha256":producer,"waveformSha256":waveform,
                "contextSha256":v1.digest({"run":run})}
        record["recordSha256"]=v1.digest(record)
        return record
    for i, (key, (_,pvt,_,_)) in enumerate(expected["events"].items()):
        for report, side, prod in ((a,"a","directEventProducer"), (b,"b","libcharxEventProducer")):
            refs={"source":bindings["source"]["sha256"], "gds":bindings["gds"]["sha256"],
                  "physicalPv":bindings["physicalPv"]["sha256"], "pex":bindings["pex"]["sha256"],
                  "models":bindings["modelClosure"]["sha256"],
                  "configuration":bindings["configuration"]["sha256"],
                  "simulator":bindings["simulator"]["sha256"],
                  "producer":bindings[prod]["sha256"], "waveform":v1.digest([side,i,"fine"]),
                  "quietBaselines":v1.digest([side,i,"baseline"])}
            coarse=v1.digest([side,i,"coarse"])
            fine_exec=execution(side+str(i)+"fine",refs["producer"],refs["waveform"])
            coarse_exec=execution(side+str(i)+"coarse",refs["producer"],coarse)
            record={"schemaVersion":ev.SCHEMA,"origin":"measured",
                "convergenceVerified":True,"references":refs,"pointIdentity":key,
                "sharedReferences":{k:refs[k] for k in
                    ("source","gds","physicalPv","pex","models","configuration","simulator")},
                "window":[0,1,2],"supplyRails":[pvt["vddVolts"],pvt["vssVolts"]],
                "samplingPolicy":{"integration":"test"},
                "execution":fine_exec,
                "convergenceEvidence":{"coarseWaveformSha256":coarse,
                    "fineWaveformSha256":refs["waveform"],"relativeTolerance":.01,
                    "fineExecution":fine_exec,"coarseExecution":coarse_exec},
                "capacitanceFarads":2e-15,"eventEnergyJoules":-1e-18,
                "eligibleForFlow":False}
            report["eventMetrics"][key]={"schemaVersion":"acg.sequential-direct-event-convergence.v1",
                "metrics":record,"relativeDifferences":{"capacitanceFarads":0,"eventEnergyJoules":0},
                "limit":.05,"coarse":reference(side+str(i)+"coarse-artifact"),
                "fine":reference(side+str(i)+"fine-artifact"),
                "coarseExecution":coarse_exec,"fineExecution":fine_exec,
                "quietBaselineReferences":[v1.digest([side,i,"coarse-baseline"]),refs["quietBaselines"]],
                "status":"measured_timestep_convergence_only","contractSatisfied":False,
                "eligibleForFlow":False}
    return c,bindings,a,b


class ContractV2Test(unittest.TestCase):
    def test_complete_and_signed_handoff_never_authorizes(self):
        c,bindings,a,b=setup()
        key=next(k for k,m in v2.expected_metrics(c)["base"].items()
                 if m["category"]=="timing" and m["identity"].endswith("/delaySeconds"))
        a["metrics"][key]["value"]=b["metrics"][key]["value"]=-1e-12
        r=v2.evaluate(c,bindings,a,b)
        self.assertTrue(r["contractSatisfied"],r)
        self.assertFalse(r["eligibleForFlow"])
        self.assertTrue(all(x<0 for x in r["eventProjection"]["eventEnergyJoules"].values()))
        self.assertIn(-1e-12,[x["directValue"] for x in r["writerHandoff"]["baseMeasurements"]])
        self.assertEqual(r["eventPointCount"],12)

    def test_omissions_and_event_binding_rejected(self):
        for mut in ("both_missing","binding","domain","run_reuse","convergence","transition"):
            c,bindings,a,b=setup()
            key=next(iter(a["eventMetrics"]))
            if mut=="both_missing":
                del a["eventMetrics"][key];del b["eventMetrics"][key]
            if mut=="binding": a["eventMetrics"][key]["metrics"]["references"]["models"]="0"*64
            if mut=="domain": c["eventDomain"]["loadsFarads"]=[123]
            if mut=="run_reuse":
                keys=list(a["eventMetrics"])
                a["eventMetrics"][keys[1]]["fineExecution"]["runId"]=a["eventMetrics"][keys[0]]["fineExecution"]["runId"]
            if mut=="convergence": a["eventMetrics"][key]["relativeDifferences"]["eventEnergyJoules"]=.1
            if mut=="transition":
                k=next(k for k,m in v2.expected_metrics(c)["base"].items()
                       if m["category"]=="timing" and m["identity"].endswith("/transitionSeconds"))
                a["metrics"][k]["value"]=-1
            with self.subTest(mut=mut):
                self.assertFalse(v2.evaluate(c,bindings,a,b)["contractSatisfied"])

    def test_distinct_timing_and_event_producers_are_bound(self):
        c,bindings,a,b=setup()
        self.assertNotEqual(bindings["directProducer"]["sha256"],bindings["directEventProducer"]["sha256"])
        self.assertTrue(v2.evaluate(c,bindings,a,b)["contractSatisfied"])
        key=next(iter(a["eventMetrics"]))
        a["eventMetrics"][key]["metrics"]["references"]["producer"]=bindings["directProducer"]["sha256"]
        result=v2.evaluate(c,bindings,a,b)
        self.assertFalse(result["contractSatisfied"])
        self.assertIn("event binding mismatch: producer",str(result["issues"]))

    def test_5_percent_and_negative_energy_projection(self):
        c,bindings,a,b=setup()
        k=next(iter(b["eventMetrics"]))
        b["eventMetrics"][k]["metrics"]["eventEnergyJoules"]=-2e-18
        self.assertFalse(v2.evaluate(c,bindings,a,b)["contractSatisfied"])

    def test_projection_takes_both_paths_and_never_clamps_negative_energy(self):
        c,bindings,a,b=setup()
        for r in b["eventMetrics"].values():
            r["metrics"]["capacitanceFarads"]=2.05e-15
            r["metrics"]["eventEnergyJoules"]=-.98e-18
        result=v2.evaluate(c,bindings,a,b)
        self.assertTrue(result["contractSatisfied"],result)
        self.assertTrue(all(v==2.05e-15 for v in result["eventProjection"]["capacitanceFarads"].values()))
        self.assertTrue(all(v==-.98e-18 for v in result["eventProjection"]["eventEnergyJoules"].values()))

    def test_cross_path_equal_waveform_bytes_allowed_but_execution_reuse_rejected(self):
        c,bindings,a,b=setup()
        key=next(iter(a["eventMetrics"]))
        aw=a["eventMetrics"][key]["metrics"]["references"]["waveform"]
        br=b["eventMetrics"][key]
        br["metrics"]["references"]["waveform"]=aw
        ex=br["fineExecution"]
        ex["waveformSha256"]=aw
        ex["recordSha256"]=v1.digest({k:v for k,v in ex.items() if k!="recordSha256"})
        br["metrics"]["execution"]=ex
        result=v2.evaluate(c,bindings,a,b)
        self.assertTrue(result["contractSatisfied"],result)
        ex["runId"]=a["eventMetrics"][key]["fineExecution"]["runId"]
        ex["recordSha256"]=v1.digest({k:v for k,v in ex.items() if k!="recordSha256"})
        result=v2.evaluate(c,bindings,a,b)
        self.assertFalse(result["contractSatisfied"])
        self.assertIn("independent paths reuse runs",str(result["issues"]))

    def test_event_handoff_preserves_each_signed_observation_and_coordinate(self):
        c,bindings,a,b=setup()
        key=next(iter(a["eventMetrics"]))
        a["eventMetrics"][key]["metrics"]["eventEnergyJoules"]=-1.02e-18
        result=v2.evaluate(c,bindings,a,b)
        self.assertTrue(result["contractSatisfied"],result)
        table=result["writerHandoff"]["eventMeasurements"]
        self.assertEqual(len(table),len(v2.expected_metrics(c)["events"]))
        row=next(row for row in table if row["pointIdentity"]==key)
        event,pvt,slew,load=v2.expected_metrics(c)["events"][key]
        self.assertEqual((row["event"],row["condition"],row["slewSeconds"],row["loadFarads"]),
                         (event,pvt,slew,load))
        self.assertEqual(row["directEventEnergyJoules"],-1.02e-18)
        self.assertEqual(row["independentEventEnergyJoules"],-1e-18)

    def test_tampered_pin_or_grid_invalidates_contract(self):
        c,bindings,a,b=setup()
        c["baseContract"]["pins"]["D"]="tampered"
        self.assertFalse(v2.evaluate(c,bindings,a,b)["contractSatisfied"])


if __name__=="__main__": unittest.main()
