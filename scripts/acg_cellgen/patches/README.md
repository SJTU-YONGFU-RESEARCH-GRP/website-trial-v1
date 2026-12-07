# SKY130 open-PDK PV native integration

Apply sky130_backend.patch to autocellgen-MR root with patch -p1. Verify the unpatched files first:

- scripts/pv/backends/base.py SHA-256 cfbd0dc673be076545520e5ebe0e2f441e2784f4793a1198bae789ca6e4255cf
- scripts/pv/backends/sky130.py SHA-256 42d4f5a0f85f08926ab19e6a3eaf576de4c81f750455fd616e3b577570001657
- scripts/pv/run_pv.py SHA-256 93fa3ce870def634e239fd5004372011f82affc6773dd746bf64780827a4051a

An administrator supplies an absolute regular JSON file using ACG_SKY130_PV_CONFIG. The profile sets enabled, pdk_root, drc_runner, lvs_runner, reference_scale, substrate, model_map, and assets; each of driver, topcheck, drc_deck, feol_deck, lvs_deck, klayout is an object with absolute path and SHA-256. The standalone driver, decks/check_single_top.rb, and decks/sky130A-feol.lydrc are required runtime assets. The second deck derives from installed sky130A.lydrc SHA-256 81cf4f998fc6fb6925ccc8618afba3dc8530058db1d0e31dc1f6ad5299e52372 with only FEOL changed from false to true; its SHA-256 is efa5c6c99d43d7311219f4ca62e8ae27d726f816aa967941eac5dffe4d0b7f30. Both decks must report zero markers. Tool and input bytes are checked before and after running.

The checked rule scope is the union of the configured two open SKY130 PDK decks with FEOL, BEOL and off-grid enabled; these decks contain explicit uncoded checks and exclusions, so this is not exhaustive PDK coverage; it is not foundry signoff. Extracted devices are device-only, with no RC parasitics. Use an independent schematic, an explicitly correct reference_scale, and a substrate name matching the layout. Four-terminal X or M MOS devices with explicit W/L and whitelisted SKY130 models are supported; other reference syntax fails closed. Existing images without the patch and runtime assets do not have this integration.
