# Scoped characterization minimum for the research library

This prospective protocol supports a practical single-TT Ibex research run. It does not change frozen diagnostic acceptance criteria or qualify existing measurements for Liberty publication. Native execution needs its separate resource authorization.

## Fixed requirement and scope

Each reported measured value requires independently acquired direct/reference values agreeing within 5%: abs(a-b)/max(abs(a),abs(b)) <= 0.05. Exact zero/zero agrees; no denominator floor is added. Signed constraints, charge and energy retain their signs. Source/PV/PEX/model identity, PVT, stimulus, measurement definition and units must match, while producer/execution provenance remains distinct. Agreement is not proof of absolute accuracy or absence of common bias.

The first library scope is TT, VDD 1.8 V, VSS 0 V, 25 C. The retained historical Ibex comparison uses the same RTL, 100 ns SDC, seed 0 and declared global activity 0.1/duty 0.5. The prospective async-inactive comparison replaces global activity with the same declared input activity and consumer propagation in both branches, because a global override can defeat the intended constant-control activity; it requires fresh results. Existing mapping diagnostics identify INV, NAND2, rising reset-DFF, rising set-DFF and one negative-level latch; they do not freeze final ORFS mapping. Support/tie cells and physical row/PDN feasibility are separate requirements.

Early physical/timing bring-up may report power unavailable. An honest timing-and-power research PPA result additionally requires mapped cells' measured power/capacitance and a validated consumer mapping. A timing-only diagnostic is not that result.

## Required coverage

| Sequential kind | Propagation arcs | Constraints | Quiet states | Single-input events |
| --- | --- | --- | --- | --- |
| Negative-level latch | D-to-Q rise/fall while open; falling GATE_N opening-to-Q rise/fall | Setup/hold for both D edges at closing; high/low gate pulse | 6 | 12 |
| Rising reset-DFF | Rising CLK-to-Q rise/fall; active reset assertion-to-forced Q | Setup/hold for both D edges; reset recovery/removal; high/low clock pulse; active reset pulse | 12 | 36 |
| Rising set-DFF | Rising CLK-to-Q rise/fall; active set assertion-to-forced Q | Setup/hold for both D edges; set recovery/removal; high/low clock pulse; active set pulse | 12 | 36 |

Counts follow scripts/acg_cellgen/sequential_bridge_contract.py: quiet_states, power_events, timing_arcs and constraint_arcs. Events include held-output transitions and FF data/clock transitions under asserted async control. Closing a latch holds old data; opening may capture or hold. Forced Q/IC/UIC does not substitute for physical history.

Delay/slew, signed constraints, input capacitance, leakage and internal energy are needed for the corresponding claimed Liberty behavior. Tables must cover the actual STA slew/load operating envelope. Choose bounded coordinates from actual use, not an arbitrary dense grid. A single point does not establish an arbitrary operating range.

Constraint trials declare state/delay criterion, sweep direction and resolution. A repeatably measured passing endpoint of a fail/pass bracket may populate an explicitly conservative research constraint, not an exact physical boundary. Fixed bisection counts or redundant exterior probes are not intrinsic requirements. Cross-path 5% comparison remains separate from trial classification.

## Prospective bounded latch event batch

The separately planned D-fall direct/independent A/B/C diagnostic stays unchanged. It is not yet a completed six-case result. For the ten subsequent latch events, prepare one frozen pair of independently acquired runs per event: 20 actual runs total. Match TT/1.8 V/0 V/25 C/100 ps/10 fF, source, numerical options, initialization history and windows exactly. Freeze executable bounds and obtain the scheduler lease before execution.

Each run checks physical state establishment, full logic/window coverage, measured current baselines, signed charge/energy and quadrature. Apply the declared baseline-envelope 1% empirical uncertainty budget to each applicable nonzero signed magnitude, plus the fixed 5% direct/independent comparison. Zero denominators have explicit exact-zero/unavailable behavior, not invented floors. Keep differential supply energy, measured-input-t50 baseline split and the documented clean-rising-Q Cload*deltaV^2 subtraction; retain raw signed quantities too.

There are no automatic fine-step/history reruns. This batch does not establish per-event step/history convergence, absolute accuracy or a bound on common DC bias. A failure is retained and receives a finite separate disposition. Do not transfer D-rise convergence to other events. Quiet-state reuse requires exact source/PVT/history/window and evidence identity, never transfer between latch and FF.

Full PVT/device Cartesian sweeps, universal metastability/equilibrium/reliability proofs, all-internal-node KCL certification, or repeating a complete official quiet grid are not prerequisites for this declared research scope. Known numerical settings, actual convergence, the applicable declared checks and fixed two-path 5% remain necessary. Existing pilot criteria are immutable.

## Evidence already available and limits

- Research latch propagation: eight delay/slew metrics at one coordinate; timing-only-actual-v3/execution-receipt.json under /home/duhaochen/dtco-m2-inputs/latch-pex-cut-aware-v1. This does not cover constraints, capacitance or power.
- Latch constraint endpoints: setup-rise/hold-rise only at coarse declared brackets; not complete constraint tables or exact limits.
- Restored official reset-DFF quiet grid: 12 states, two paths/two steps, 48 cases. This is an official restored-cell finite-window result, not characterization of the new research FF.
- Latch D-rise event: authenticated reused A plus fresh B/C and independent measurements; all 12 paired Q/capacitance/energy comparisons pass 5%, maximum 0.02608045%. Completion receipt is independent-moderate-BC-window23-v1/completion-receipt.json under the baseline-relative-event-policy-v1 directory in sequential-tools/sequential-direct-events-v2-20261118/latch-no-run-v2.
- Original current-plateau failures, timeout and representational-coverage failures remain preserved. Additive reanalysis and the prospective empirical policy do not relabel the original contract PASS.

## Energy-to-Liberty consumer boundary

Current sequential_energy_mapping_v1.py already separates input-only one-dimensional groups from load-dependent output-pin groups. Its measured-load mean has a separate declared spread check; that is not the user's two-path comparison. The serializer still requires diagnostic-v2-edge-partition-unverified and is not flow authority.

The actual-v4 consumer diagnostic now passes all 14 installed-OpenSTA cases: all six latch groups with signed sentinel energies at 10/20 fF, typed reset/set FF clock-to-Q pairs, and single-edge async tables compared with explicit opposite-edge zero tables. The fixed analytical model uses 0.1 toggles/100 ns, duty 0.5 and explicitly annotated Q density; this demonstrates that consumer accounting reproduces the declared model, not physical activity correlation. All cases exited zero in 0.6773 s total. The pinned receipt is /home/duhaochen/dtco-m2-inputs/sequential-consumer-mapping-v2/actual-v4/receipt.json (SHA-256 856eb761df977f49855eb79919f4c132f98c337d9add7f295a03392aec7c6300).

The scoped steady-state Ibex operating assumption now explicitly holds reset/set inactive in both branches and excludes startup. Actual STA control density must be zero with the correct inactive duty, using the same frozen activity policy/SDC/lockfile. Both branches require fresh power evaluation; an older official power baseline cannot be reused under changed activity. This limits power coverage to 8 inactive-control quiet states and 16 normal data/clock events per FF. After actual linked-consumer constant-control proof, this restricted operating mode also excludes asynchronous assertion timing, recovery/removal and asynchronous-control pulse requirements: those events cannot activate within the declared mode. Normal CLK-to-Q, setup/hold, clock pulse and measured input-capacitance coverage remain required. Unrestricted asynchronous operation and async-asserted power remain unavailable, not zero. The prepared operation hook is not itself proof; each actual branch must pass the control readback.

The normal-ff-consumer-v3 diagnostic verifies exact-once allocation of all 16 normal events with signed distinguishable energies at two loads. Capture-rise energy belongs to the Q output group; its complementary clock-input rise entry is a provenance-labelled allocation zero, while the measured clock-fall energy stays in that input group. All 8 required observable-Q-condition cases match the independently computed balanced/asymmetric activity model. Four balanced IQ controls match, but four asymmetric IQ controls overcount by 3.08 microW: expected 5.59/7.27 microW versus 8.67000108/10.35000059 microW. This decisive control is retained, not called a 16-case pass. The 16 processes exited zero, cumulative native time 0.64381 s. Receipt: /home/duhaochen/dtco-m2-inputs/sequential-consumer-mapping-v2/normal-ff-consumer-v3/receipt.json (SHA-256 0fc8cb10aa7cba3340b61e4113b368a10adfd856d9403e2ea71ab22a6f75d40a).

New sequential_scoped_ff_liberty_v2.py emits observable Q conditions and the declared normal-event allocation with its full ledger. It requires explicit steady-state scope, all existing timing/constraint and measured input-capacitance inventories, and exact normal leakage/event-energy coverage. Its capacitance input assembly requires signed charge, measured signed input voltage change, declared source-current convention, actual before/after plateau windows and raw record references. Effective capacitance is charge into the cell divided by signed voltage change; source-current sign conversion is explicit, with no absolute value, clipping or zero default. Missing evidence, edge/prestate mismatch, nonfinite or nonpositive effective capacitance fails closed. Falling negative charge and falling negative voltage change can yield positive capacitance. The adapter preserves transform provenance; independent artifact authentication and the fixed 5% two-path gate are still external prerequisites. The old serializers and frozen receipts remain unchanged.

The new scoped serializer, allocation and consumer tests preserve eligibleForFlow=false. Source/Liberty/Tcl/runtime provenance is retained; the consumer fixtures are synthetic and claim no measured cell power, emitted research-library admission or whole-Ibex PPA. Arbitrary correlated activity, async-asserted power and nonzero-VSS OpenSTA power mapping remain outside this scoped serializer.

For future constraint batches, each midpoint needs one fresh direct and one fresh independent trial at the same offset; repeat the final fail/pass endpoints, not every interior search point. Shared search coordination does not merge independent acquisition/classification. Preserve both measured boundaries, apply the fixed 5% comparison and retain any classification disagreement. This optimization does not alter an already frozen continuation.
