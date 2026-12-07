# Sequential characterization integration boundary

The reset-DFF bridge cannot currently be completed by configuration alone. This is a source-interface inventory, not a characterization result. No simulator or EDA tool was run for this audit. Existing combinational bridge behavior remains unchanged.

## Reusable interfaces

- `scripts/acg_cellgen/sequential_direct.py`: `validate_request(payload)` and `DirectProducer(payload, output, cancel).run()` consume `acg.sequential-direct.v1`. The request binds a structural contract, exact subcircuit/port-role map, extracted netlist and extraction evidence, source/GDS/PV/model/tool refs, model sections and finite simulation/search budgets. It generates real direct timing, constraint, leakage and event-energy observations with retained native artifacts. It explicitly leaves every capacitance metric unavailable and returns partial coverage; it is not a complete library producer.
- `sequential_direct_events_v2.py`: `run_events()` produces event-domain measurements and coarse/fine comparisons. Its output explicitly excludes independent cross-path validation, longer-initialization convergence, complete timing/constraints and Liberty publication. It supplements the direct path rather than completing it.
- Installed `/home/duhaochen/LibCharX/libcharx/config.py`: `CellConfig(is_sequential=True, clock_pin=..., sequential=SequentialCellConfig(...))` supports positive-edge DFF data, optional scan and asynchronous clear metadata. `Characterizer.run()` supplies CLK-to-Q tables and `SequentialConstraintCharacterizer.run()` supplies setup/hold, pulse-width and clear-related analyses. Require `characterization.spice_backed=true`; synthetic/placeholder mode is not measured evidence.
- `sequential_bridge_contract.py`: `make_contract`, `expected_metrics`, and `evaluate` define metric identities, conditions, grids, state/history and source bindings. `evaluate` checks declarations and a fixed 5% comparison; it does not authenticate artifacts or confer admission. Its comparison denominator is `max(abs(a),abs(b))`, so it must not silently replace another bridge's documented denominator.
- `sequential_timing_artifact_verifier_v1.py` and `sequential_artifact_verifier_v2.py` replay particular direct artifact families. Their producer/version bindings must remain explicit; they are not general LibCharX-output adapters.

## Missing interfaces

1. **Complete configurable direct output.** The current generic direct producer intentionally has no state-preserving input charge/capacitance producer. Its unavailable metrics cannot be filled from configured pin capacitance, placeholders, or historical measurements of another cell. A reusable producer must return the required measured pin quantities and their definition, units, conditions, state/history and raw artifacts.
2. **Configurable LibCharX result normalization and raw provenance.** `sequential_libchar_crosscheck.py` is a hardcoded `sky130_fd_sc_hd__dfrtp_1`, single-condition setup/hold diagnostic with a private `_find_constraint` call. It produces no complete Liberty or full paired metric report, and explicitly notes differing initialization/transient conventions. It is not a configurable counterpart to `DirectProducer`.
3. **Matched metric domains.** The direct contract enumerates state/event-specific energy, leakage and capacitance contexts. Native LibCharX outputs cannot be assumed to contain matching contexts merely because timing exists. A class adapter needs explicit supported identities and missing coverage; absent native power entries must not become measured zeros.
4. **Generic emitted-library evidence.** `sequential_scoped_ff_*` timing, capacitance, leakage and energy mappers bind fixed historical paths, hashes, cells, conditions or grids. They are useful scoped replay examples, not producers for varying workflow candidates. Their experimental records must not be rebound to a new candidate.

## Required upstream output contract

Each path must expose a versioned, machine-readable report with:

- Exact selected master/subcircuit and signal/PG pin roles; reset polarity; source, GDS, successful PV, extracted PEX, model closure/section and tool-source refs.
- Actual PVT and declared axes; metric identity, SI unit and measured value for each supported timing/constraint/loading/leakage/energy context. Include explicit missing identities rather than inferred coverage.
- Initialization and stimulus definition, state/history checks and actual crossing conventions. Constraint records retain own-path baseline, real PASS/FAIL bracket, endpoint evidence, criterion and search budget.
- Raw/deck/native-result refs and actual process outcome sufficient for the existing validators to reproduce the reported quantities; configured values and pass booleans alone are not measurements.
- The numerical checks required by the chosen existing producer contract and a documented, fixed per-metric 5% cross-path comparison. Distinguish observed agreement from numerical convergence and from library admission.
- A Liberty artifact whose emitted cells, pins, units, sequential semantics, tables and numeric contents agree with the authenticated reports, with complete selected-master coverage at the integration boundary.

Once these outputs exist, a thin class-aware adapter can validate the explicit sequential config, dispatch the two existing producers, normalize matching supported outputs, compare them and publish ordinary workflow artifacts. It must preserve PV/PEX/model bindings and reject incomplete coverage. No new measurement algorithm is authorized by this document.

## Other sequential categories

The installed native metadata and writer expose asynchronous clear, not preset. Discovery can label a latch but does not supply a latch characterization backend or latch Liberty state block. The platform scan adapter requires 1–3 sensitizable combinational inputs and assumes timing arcs, so zero-input tie cells also need an explicit upstream/static-output path. These categories must report unsupported capability until their real producer interfaces exist; reset-DFF configuration is not a substitute.
