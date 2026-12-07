# Optional selected M1 windows

The LEF writer defaults to its existing full-connected-component PORT behavior. A request may instead add an absolute `pinWindows` path to a JSON file with this deliberately narrow schema:

```json
{"schemaVersion":"acg.lef.pin-windows.v1", "gdsSha256":"<sha256>", "manifestSha256":"<sha256>", "topcell":"<routed top>", "dbuUm":"0.001", "signals":{"A":[[120,120,160,160]], "Y":[[520,120,560,160]]}}
```

Coordinates are integer GDS database units and each rectangle is `[left,bottom,right,top]`. Every non-power signal must occur exactly once as a key, with one or more non-overlapping windows; each window must lie completely within one connected M1 conductor labeled for that signal and within the cell boundary. Hash, top cell and exact DBU must bind the supplied GDS and routed manifest. The writer exports only those signal windows as PORT geometry and accounts for the remaining original routing metal as OBS. Power/ground components and their existing overhang policy remain unchanged. It verifies the PORT/OBS partition against the original routing regions and records the window evidence hash and counts.

This file is a geometry selection, not evidence that windows are legal track access points. No global track phase, VIA1 or M2 landing, spacing, pin-access count capability, native generation binding, or row qualification is established here. An upstream authenticated producer must enforce its own validated access policy; do not accept caller-supplied selections as proof of an access feature. Unsupported native count/phase controls remain unavailable.
