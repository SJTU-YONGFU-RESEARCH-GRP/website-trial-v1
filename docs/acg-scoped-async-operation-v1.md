# Scoped async-inactive Ibex operating mode

This is a new prospective research operating policy, not a reinterpretation of
any frozen full-mode contract or prior failed measurement. The official-library
native proofs below verify installed consumer behavior; the treatment remains
unproven. The standalone checker never admits a library.

The frozen mapped Ibex netlist contains 1936 reset FFs and 9 set FFs. Of the
reset pins, 1663 connect directly to scalar top input rst_ni and 273 to literal
one. All nine set pins connect directly to rst_ni. These are active-low controls.
The reference pins RESET_B/SET_B correspond to treatment RN/SN; the existing
physical-bringup request binds both mappings and their semantic evidence.
Any other connection, missing instance/pin, mismatched master, or unknown logic
is unsupported and fails closed.

The new common mode requires a fresh STA process and the same base SDC,
case-analysis overlay, analytical activity policy and source lock in both
branches. Apply set_case_analysis 1 to rst_ni only. Never force case values on
individual FF control pins. Enumerate every selected FF and require actual
consumer-propagated logic one at every actual asynchronous pin before annotating
their analytically implied density zero/duty one. Read back every pin afterward.
Zero density alone is not a proof of inactive logic.

The old set_power_activity -global policy must be removed. In the inspected
OpenSTA Power::findActivity and findSeqActivity source it overrides per-pin
activity; it also skips activity propagation. The new declared model uses input
defaults activity 0.1/cycle, duty 0.5, clock activity from the common SDC, and
consumer propagation. rst_ni and the already-proven constant control pins get
explicit density zero/duty one. D/Q activity remains a vectorless analytical
estimate; this proves no waveform correlation or real workload trace.
An old official power run under the former global policy is not a baseline
for this new comparison: both reference and research must be freshly evaluated.

Only after the actual constant/readback proof succeeds may the scoped metric
requirements exclude async assertion-to-Q, async recovery/removal, active-control
pulse width, and asserted-control energy/leakage. Such transitions cannot occur
during this steady-state mode; reset/startup/deassertion are excluded. Ordinary
clock-to-Q, D setup/hold, high/low clock pulse, required measured input caps,
normal 16 D/clock event energies and 8 inactive-control quiet-state leakage
remain required. Relevant emitted measurements still require the fixed two-path
5% agreement. Full async-active mode remains unavailable, not assigned zero.
No Liberty, physical qualification, or downstream admission follows from this
declaration or its standalone parser.

Implementation: scripts/acg_cellgen/scoped_async_operation_v1.py generates
separate mapping-aware hooks and verifies complete policy-bound readbacks.
The external evidence is /home/duhaochen/dtco-m2-inputs/scoped-async-operation-v2.
The corrected static official-library probe completed in 15.911 seconds. The
fresh dynamic runtime-hook probe completed in 15.23 seconds, with 1946 actual
sequential instances: 1936 reset FFs, 9 set FFs and one latch. All 1945 async
pins read back logic one, density zero and duty one. Counts are observations
of this diagnostic, not hardcoded requirements for later synthesis inventories.
The dynamic probe's native process succeeded and cleanup was verified empty;
its original wrapper receipt retains a postprocess import failure. The additive
runtime-hook-proof-v1/actual-official-v1/readback-reanalysis.json authenticates
and parses the retained native output without rerunning the consumer.

paired_ibex now binds the mode, exact runtime helper closure and common policy,
checks the actual linked master/control inventory, and retains policy-bound
readback against the actual mapped Verilog, final DEF and selected Liberty.
Shared input/results assumptions show the restricted operating mode. Focused
Python/TS tests and both typechecks passed. Actual treatment execution and a
complete two-branch run remain pending; historical global-activity results
cannot be compared as if they used this policy.

Source mechanisms inspected: OpenROAD/src/sta/sdc/Sdc.tcl set_case_analysis;
search/Search.i pin_sim_logic_value; search/Sta.cc simLogicValue (ensures constant
propagation); search/Property.cc pin/port activity and instance ref_name;
power/Power.cc ensureActivities/findActivity/findSeqActivity; power/Power.tcl
input activity and unset commands. Source-tree inspection is API mechanism
evidence, not proof of installed binary build provenance. The retained official
native output establishes the observed API compatibility within the stated scope.
