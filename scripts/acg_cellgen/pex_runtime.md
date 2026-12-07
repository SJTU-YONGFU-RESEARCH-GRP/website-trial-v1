# SKY130 distributed RC runtime

`pex_kpex.py` runs the released KPEX 0.6.5 analytical 2.5D **RC** backend with KLayout **0.30.5** in both its Python API and CLI. It does not use Magic or OpenRCX. The 0.9.0/0.30.13 environment and early probes in the runtime directory are feasibility diagnostics only and must not be used as pinned evidence.

The isolated runtime is `/home/duhaochen/dtco-m2-inputs/pex-tools`. No machine-global files were changed. Python 3.12 creates `venv-0305`; install exact packages with:

```
python3.12 -m venv venv-0305
venv-0305/bin/python -m pip install --report install-0305-report.json klayout-pex==0.6.5 klayout==0.30.5
```

The installation report retains every resolved wheel URL and SHA256. The released KPEX metadata declares KLayout >=0.30.3 for this version. The newer releases' >=0.30.12 dependency is not applicable to this pinned older release.

The official Rocky Linux 9 RPM was downloaded from:

https://www.klayout.org/downloads/RockyLinux_9/klayout-0.30.5-0.x86_64.rpm

Its MD5 matches the publisher's download page `82d59e368eef9701e4c5a0bc520720c0`. SHA256 is `0fa9efd5593138cf65c37c37765c23bbce43d2b4ae151382bb59633db8e516a5`. It was unpacked without installation:

```
mkdir klayout-0305-root
cd klayout-0305-root
rpm2cpio ../klayout-0.30.5-rocky9.rpm | cpio -idm
```

The RPM executable has a machine-global RPATH. Merely setting LD_LIBRARY_PATH still loads the host's 0.30.7 libraries. The adapter invokes the system ELF loader with `--inhibit-rpath '' --library-path <isolated-root>/usr/lib64/klayout`, verifies the reported CLI version, and checks that every loaded `libklayout_*` comes from the isolated root. It records the full runtime inventory, loaded-library listing, exact Python API inventory, and KPEX source/technology inventory in the evidence. The unmodified original RPM is also bound by SHA256.

Run the adapter with the isolated interpreter:

```
setsid --wait venv-0305/bin/python scripts/acg_cellgen/pex_kpex.py --input frozen-input.json --output fresh-output --timeout 120
```

Input fields are `gds:{path,sha256}`, `cell`, exact `ports` array, required `substrateNet`, `runtimeRoot`, `runtimeArchive:{path,sha256}`, `installationReport:{path,sha256}`, and three trusted inventory refs `expectedRuntimeInventory`, `expectedKpexInventory`, `expectedPythonKLayoutInventory` (each `{path,sha256}`). The runtime/container profile must lock these trusted baselines independently; an archive hash alone does not authenticate unpacked files. Fresh runtime and package inventories must match the trusted baselines before extraction. Historical golden inputs are retained as `pex-tools/{inv,nand2,xor3}-input-final.json`; these predate required `substrateNet`. Updated explicit examples are `pex-tools/staged-process-fence-substrate/{official-vnb-input,generated-vss-input}.json`. The required `substrateNet` must be an exact declared port identifier. The worker passes that literal to the LVS deck's `lvs_sub` parameter through KPEX's runner API and records it in `substrateParameter.lvs_sub`; aliases and inferred substrate mappings are rejected. The official six-port fixture declares VNB; the generated four-port fixture declares VSS. These are distinct frozen profiles. It does not rewrite extracted devices, fabricate R/C elements, or alter their dimensional conventions. SKY130 X-device W/L are micron-valued and characterized with scale=1u; extracted R/C use SI SPICE suffixes, including attofarads. A real ngspice AC probe confirmed that its `a` suffix means 1e-18.

Successful output `extraction-evidence.json` uses `acg.extracted-spice.v1`, `extractionScope:parasitic-rc`, and `parasiticsIncluded:true`. KPEX `--check y` verifies the distributed RC network against its LVS database. Extracted SPICE must contain supported native devices, positive finite R and C, and exact expected port coverage. The complete raw extracted netlist is retained unmodified. KPEX uses a dummy schematic for extraction, whose LVS mismatch is expected; this **does not replace** the independently retained actual DRC/LVS proof for the same GDS.

This is analytical 2.5D extraction, not signoff extraction. Final golden proofs are under `/home/duhaochen/dtco-m2-inputs/pex-golden/locked-{inv,nand2,xor3}`. The bridge independently measures direct-ngspice and LibCharX metrics under identical frozen model/PVT/slew/load conditions and retains both Liberty outputs. It must reject any missing/nonfinite metric or symmetric relative difference above 5%. Native golden results do not certify future generated layouts.

Primary sources: [KPEX upstream](https://github.com/iic-jku/klayout-pex), [KPEX package metadata](https://pypi.org/project/klayout-pex/0.6.5/), [KLayout official downloads](https://www.klayout.de/build.html).

The retained initial characterization policy adds an explicit 2 us pretransition initialization to a 100 us power window, 0.6 ps fine step and 50 ns plateau step. Both measurement paths share the policy and actual measurement windows. The field is opt-in; an omitted field preserves the existing DTCO scan behavior. A retained NAND2 1 us versus 2 us convergence receipt is `pex-golden/nand2-pretransition-convergence.json`. Initial characterization requests are `pex-golden/locked-{inv,nand2,xor3}-pre2us-input.json`; measured outputs are `pex-golden/measured-{inv,nand2,xor3}-2us`. INV and NAND2 passed; XOR3 exceeded its retained 240 s native power timeout and must not be reported as accepted. Check each result's accepted status before use. A second INV run and `pex-golden/inv-reproducibility.json` record exact numerical reproducibility for both metric maps; this is tool reproducibility, not Ibex acceptance.

Run characterization with `/home/duhaochen/LibCharX/.venv/bin/python scripts/acg_cellgen/char_bridge.py --input frozen-request.json --output fresh-output --timeout 600`. This existing Python 3.9.25 environment has the LibCharX dependencies; the separate Python 3.12 PEX environment is not the characterization environment. Preflight imports validate the actual configured interpreter's dependencies. Direct ngspice measurement scalars are printed at full precision after measurement; its default six-significant-digit interactive `.measure` output is inadequate for picosecond differences at a microsecond absolute start time. Both direct and LibCharX Liberty files are retained explicitly; selecting one is an integration decision, never an automatic choice of a more favorable result.

Optional `powerReplicaBatchSize` divides dynamic replicas into serial native decks; each has independent ideal sources, nets, state and load, with only ideal reference ground shared. Static replicas run once. Every expected condition must be present exactly once, and each existing rail/current/energy settling gate still applies. Omission preserves the original monolithic path. `power-measurement-plan.json` retains the complete condition inventory, actual windows and measured/timeout status. The native INV/NAND2 batching comparison is retained in `pex-golden/native-power-batch-validation.json`.

An optional paired `ngspiceStartup:{path,sha256}` and `ngspiceThreads` policy pins a private file named `spinit`. Native preflight must observe the declared thread count; unexpected home/current-directory `.spiceinit` overrides fail closed. Its hash and actual observation bind both paths and the characterization conditions. The private one-thread startup preserves the global startup contents and appends `set num_threads=1`; no global startup was edited. INV/NAND2 direct and LibCharX metric maps match their eight-thread runs numerically exactly (`pex-golden/native-startup-validation.json`). A serialized identical XOR3 edge also matched exactly, but showed no wall-time speedup (`pex-golden/xor3-edge-thread-comparison.json`); this policy reduces CPU spinning, not demonstrated elapsed time. Frozen startup copies are recorded in `pex-golden/ngspice-startup-source-snapshots.json`.

The completed XOR3 window diagnostic used common 8 us trajectories in each independent path to assess 4 us versus 8 us energy windows, with explicit settling checks at both endpoints. These are two intervals of shared trajectories, not independent repeat runs or complete characterization. Its retained request/result are `pex-golden/private-batched-xor3-window8us-input.json` and `pex-golden/xor3-common-trajectory-probe/result.json`. The convergence diagnostic passed all32 power/leakage metrics at both endpoints in both paths. A subsequent fresh complete8us XOR characterization reran all timing and power and passed86 metrics with maximum symmetric difference0.7673%; both Liberty files passed reader checks. Independent power runs reproduced all32 reference waveform files byte-for-byte and direct metrics numerically exactly. The existing Liberty .12g serialization accounts exactly for tiny raw-versus-parsed reference differences. Receipts are `pex-golden/xor3-native-waveform-repeat.json` and `pex-golden/native-batched-final-receipt.json`. INV8us passed10 metrics; NAND2 retains its validated100us20-metric profile because the8us request failed the unchanged current-settling gate. Per-cell conditions are identical across the two characterization paths; the three cells do not share one power-window duration.

The PEX driver requires its own dedicated process-group leader. Native KPEX/KLayout descendants inherit that group so the outer worker can fence them with a group SIGKILL on cancellation or restart. The driver rejects shared-group execution before launching extraction. Local timeout/SIGTERM cleanup sends bounded TERM then KILL to same-group descendants using pidfds; it cannot handle an individual leader SIGKILL. CLI execution therefore uses `setsid --wait`; the server process runner must supply an equivalent dedicated group and kill the entire group on hard cancellation. Real nested KPEX/KLayout SIGTERM and hard-group-kill tests passed for the exact integrated source; receipt `pex-golden/staged-pex-substrate-process-fence/receipt.json` records observed PIDs/groups and no active survivors. The integration copied these tested source bytes exactly and does not relabel earlier receipts.

Observed Python/host runtime inventories remain research evidence, not independently qualified container closure. The integrated-source inventory is generated separately under `pex-golden/observed-pex-runtime-integrated-substrate`; older observed inventories and sources remain retained unchanged. An administrator must independently pin the expected inventory and verifier before treating these observations as trusted runtime policy.
