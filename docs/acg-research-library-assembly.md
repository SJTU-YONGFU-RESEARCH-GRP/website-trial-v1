# Research library bootstrap assembly

`server/modules/acgCellgen/researchLibraryAssembly.ts` removes the requirement for an existing treatment library. The production entrypoint `assembleOwnedResearchLibrary(repos, storage, input, signal?)` first resolves completed owner-scoped workflows through `resolveCandidateWorkflowInputs`. A caller already holding that server-resolved snapshot may use `assembleResearchLibrary`; snapshots and file paths must never come from HTTP.

Input combines `ownerId`, `workflowIds`, optional fixed `nativeProfiles`, exact `requiredMasters`, `expectedSite`, private `outputParent`, `outputName`, fixed `gds: {python, sources, timeoutMs}`, and the current worker's `ownsFence` callback. The low-level form replaces owner/workflow/nativeProfiles with `selection`.

The first master in deterministic name order becomes the generated bootstrap. All others are added from their own generated artifacts. The singleton case uses a replace-self operation through the existing assemblers. No official treatment master or official baseline is inherited. Each source must contain its single declared logical master, use the same profile/SITE and match the existing assembler's exact Liberty and LEF context rules. No arbitrary global header normalization occurs.

Outputs are immutable GDS and Liberty/LEF packages plus an atomically published `<outputName>.research-library.json` commit manifest binding the workflow snapshot, bootstrap, required masters and underlying package manifests. An interrupted attempt can leave individual subpackages, but these are not a committed research library without the final manifest. Identical completed requests reopen; changed or tampered sources fail. Return values include `liberty`, `lef`, `masterList`, `commonGds`, `manifest`, `directory`, `status: 'constructed'`, and `eligible: false`.

This is construction only. Existing template construction and qualification gates still follow; incomplete required coverage, unavailable generating workflows, or incompatible contexts remain explicit failures. It does not fabricate a research library or run EDA. The micro-GDS tests are synthetic engineering fixtures, not measured or qualified cells.

Focused check: `node node_modules/vitest/vitest.mjs run test/modules/acg-research-library-assembly.test.ts` (Node 24): 4 passed, actual process 2174170 exit 0. The fixture invokes the existing stdlib Python GDS merger and verifies output bytes and source manifests.
