#!/usr/bin/env python3
"""Independent LibCharX sequential API diagnostic; no Liberty output."""
import hashlib
import json
import os
from pathlib import Path
import sys

def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    direct = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=False)
    original = json.loads((direct/"evidence.json").read_text())
    sys.path.insert(0, "/home/duhaochen/LibCharX")
    from libcharx.config import CellConfig, PinConfig, PinDirection, SequentialCellConfig, SequentialCharacterizationSettings
    from libcharx.sequential_characterization import SequentialConstraintCharacterizer, sequential_constraint_scenarios
    from libcharx.spice import SpiceSimulator
    os.environ["SPICE_SCRIPTS"] = str(direct/"startup")
    os.environ["HOME"] = str(direct/"home")
    os.environ["OMP_NUM_THREADS"] = "1"
    model = direct/"models"
    for name, expected in original["modelFiles"].items():
        if digest(model/name) != expected:
            raise ValueError("model hash mismatch: "+name)
    entry = model/"sky130-tt-teaching-cells.spice"
    text = entry.read_text().replace(".lib tt", "* tt section").replace(".endl tt", "* end section")
    import re
    text = re.sub(r'\.include "([^"]+)"', lambda m: '.include "'+str(model/m.group(1))+'"', text)
    wrapper = out/"model-wrapper.sp"
    wrapper.write_text(".param fnoicor=0 sw_stat_mismatch=0\n"+text)
    cellpath = direct/"cell.sp"
    ports = ["CLK","D","RESET_B","VGND","VNB","VPB","VPWR","Q"]
    pin_types = [PinDirection.INPUT]*3+[PinDirection.GROUND]*2+[PinDirection.POWER]*2+[PinDirection.OUTPUT]
    cell = CellConfig(name="sky130_fd_sc_hd__dfrtp_1", netlist_path=str(cellpath),
                      is_sequential=True, clock_pin="CLK",
                      sequential=SequentialCellConfig(data_pin="D", output_pin="Q", next_state="D",
                                                      async_clear_pin="RESET_B", static_inputs={"RESET_B":1.0}),
                      pins=[PinConfig(name=name,direction=direction) for name,direction in zip(ports,pin_types)])
    settings = SequentialCharacterizationSettings(bisection_iterations=11, search_min_offset=-0.15e-9,
                 search_max_offset=0.5e-9, cycle_time=2e-9, settle_time=1e-9, degradation_pct=10)


    class RecordingSimulator(SpiceSimulator):
        def run_simulation(self, bench, **kw):
            n = len(list(out.glob("bench-*.sp")))
            (out/f"bench-{n}.sp").write_text(bench)
            result = super().run_simulation(bench, **kw)
            (out/f"wave-{n}.json").write_text(json.dumps({"success":result.success,
                "error":result.error_message,"time":result.time_points,
                "voltages":result.voltages,"settings":kw}))
            return result
    sim = RecordingSimulator(simulator_path="/usr/local/bin/ngspice", working_dir=str(out/"work"),
                             timeout=30, retries=0)
    stats = {}
    def inc(name, amount):
        stats[name] = stats.get(name,0)+amount
    char = SequentialConstraintCharacterizer(cell=cell, ports=ports, simulator=sim, includes=[str(wrapper)],
                vdd=1.8, temp_c=25, output_load_f=8.716644520785195e-15,
                sim_time_step_s=2e-12, settings=settings, inc_stat=inc, max_workers=1)
    scenarios = sequential_constraint_scenarios(cell.sequential)["D"]
    results = {}
    for kind in ("setup","hold"):
        for qdir in ("rise","fall"):
            # Hold checks the state before the data transition.
            data_direction = qdir if kind == "setup" else ("fall" if qdir == "rise" else "rise")
            scenario = scenarios[data_direction]
            boundary = char._find_constraint(scenario=scenario,kind=kind,
                        clock_slew_s=12e-12, constrained_slew_s=12e-12)
            results[kind+"_"+qdir] = {"libcharBoundarySeconds":boundary,
                        "direct":original["searches"][kind+"_"+qdir], "dataDirection":data_direction}
    report = {"schemaVersion":"acg.sequential-libchar-crosscheck.v1","eligibleForFlow":False,
              "directEvidenceSha256":digest(direct/"evidence.json"),"writerSha256":digest(__file__),
              "modelWrapperSha256":digest(wrapper),"sourceSha256":digest(cellpath),
              "libcharCodeSha256":{name:digest("/home/duhaochen/LibCharX/libcharx/"+name)
                  for name in ("sequential_characterization.py","sequential_bench.py","spice.py","config.py")},
              "criterion":"max(1.1 times baseline, baseline + 5 ps)",
              "note":"LibCharX uses 12 ps 20-80 slew = 20 ps full ramp; its transient and reset initialization differ from direct bench.",
              "results":results,"stats":stats}
    (out/"evidence.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(results,indent=2))

if __name__ == "__main__":
    main()

