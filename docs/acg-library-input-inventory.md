# Research-library input candidates for Ibex

This is a syntax inventory, not a qualified library or a demonstration of logical equivalence. The unmodified MR example `netlist/sky130_9T.sp` contains 140 subcircuits; the source used for the diagnostic is SHA-256 `1e6ba06781ad6a4f2b94dece5f969b68e9f291b3be1400956d23951ee3d4b087`. The exact selected transistor records, source line ranges and individual hashes are retained in `/home/duhaochen/dtco-m2-inputs/library-inputs-diagnostic/selected/manifest.json`; the original is unchanged. Its `nmos` and `pmos` tokens are placeholders, not an independently verified SKY130 BSIM binding. Caller-supplied port directions below are hypotheses that require electrical validation.

| Candidate | Ports in source order | Transistors | Intended investigation |
| --- | --- | ---: | --- |
| inv_x1 | A X VDD VSS | 2 | inversion and buffering basis |
| nand2_x1 | A1 A2 X VDD VSS | 4 | NAND basis |
| nor2_x1 | A1 A2 X VDD VSS | 4 | NOR candidate |
| buf_x1 | A X VDD VSS | 4 | buffer candidate |
| fdprbq_x1 | Q CK D RD VDD VSS | 25 | reset-labelled sequential candidate |
| fdpsbq_x1 | Q CK D SD VDD VSS | 25 | set-labelled sequential candidate |
| fdpmq_x1 | Q CK D0 D1 S VDD VSS | 28 | mux-labelled sequential candidate |
| ldnq_x1 | Q G D VDD VSS | 12 | latch candidate |
| ldpq_x1 | Q G D VDD VSS | 12 | latch candidate |

Every selected device uses an `nmos` or `pmos` token, explicit n/u dimensions and a body tied respectively to VSS or VDD. No function, pin direction, clock edge, asynchronous control polarity, metastability, electrical contention or support for a physical implementation follows from its name or from passing syntax checks. In particular the reset/set-labelled examples clamp a node that is also driven internally: characterize transitions, drive contention and the resulting state before considering them usable.

A plausible *functional target*, subject to proof, is an inverter plus NAND2 (a Boolean-complete basis), an electrically valid buffer/clock driver, and sequential implementations matching the actual RTL and mapping semantics. The converted Ibex RTL contains positive-edge registers with active-low asynchronous reset; the existing mapped baseline includes 1,663 `dfrtp_1`, 273 `edfxtp_1`, 10 `dfstp_2` and one `dlxtn_1`. Enable can potentially be implemented with a verified data mux and flip-flop, and set/reset values can potentially be represented by inversion, but only if reset behavior, timing and clocking are formally and electrically equivalent. The mapped histogram is evidence of this synthesis, not a demand to recreate 81 HD master names. Clock gating and test-enable semantics need separate verification. The complete baseline inventory and physical requirements are in `acg-research-library-readiness.md`.

The importer `scripts/acg_cellgen/library_inputs.py REQUEST.json` accepts schema `acg.library-input.request.v1`: an absolute source path and its SHA-256, a list of exact cell names with explicit directions for every port and declared power/ground, and a new absolute output directory. It requires a single matching subcircuit, one-line four-terminal M/X devices with exactly W and L in explicit n/u SI units, exact supported model tokens and correct body supplies. Unknown models, unrecognized parameters, missing or inconsistent pin declarations and ambiguous sources fail. It emits one input per cell with explicit PININFO and a hash-bound manifest; it does not alter the source or assert that declared directions are correct. Other native syntaxes require explicit parser extension and tests rather than guessing a transistor polarity.

Before a complete research flow, independently bind the devices to frozen real PDK models, generate each required network, pass DRC/LVS and abutment, verify combinational truth tables and sequential behavior, characterize combinational and sequential timing/power including setup/hold and recovery/removal, and demonstrate actual synthesis and mapping. Research-site compatible tie, filler, tap, clock, antenna and any necessary decap cells and verified rails/wells remain separate blockers. No official-HD physical cell is assumed compatible with a research row.
