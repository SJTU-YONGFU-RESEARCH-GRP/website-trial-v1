# AutoCellGen-MR container build

This is a frozen **baseline build**, not a foundry physical-verification result. It exports tracked source files without modifying the checkout. Untracked files and changes made after the export are absent. The separate GF180 and SKY130 directories are the native source profiles, not interchangeable rule sets. In this snapshot, the GF180 configuration identifies its verification profile as `routability_research`; the SKY130 PV backend is a stub. Packaging the profiles does not make either a foundry DRC/LVS signoff.

The x86-64 build binds these inputs:

- Ubuntu 22.04 image manifest `sha256:45e9ddc6895604674618a409ca9f73d301da8fdb75fe330e8e9a27b3b219e4ad` and signed Ubuntu snapshot `20261117T000000Z`. The image records resolved package versions in `/opt/acg/ubuntu-packages.txt`.
- [CMake 3.16.9 official binary](https://github.com/Kitware/CMake/releases/download/v3.16.9/cmake-3.16.9-Linux-x86_64.tar.gz), SHA-256 `96d79367dcafb47d606573a4687021d3cb18dd53d83458fc1d6d9c89bf31b553`, checked against Kitware's published SHA-256 manifest.
- [KLayout 0.30.5 official Ubuntu 22 package](https://www.klayout.org/downloads/Ubuntu-22/klayout_0.30.5-1_amd64.deb), SHA-256 `18235fb899620079b2ab449f92908cbb53d921456ae09438ca722570cd154f87`; its MD5 was also compared to the publisher's download page.
- Source archive SHA-256 `5a9b63b57a9f67d038308ad57fc9009ac9c0968497c30d4046e9278e5c99b840`. It contains the tracked `proj/autocellgen-MR` and `tools/z3` trees from `/home/duhaochen/AutoCellGen_TY` at HEAD `561cbcf3cec21d78a9747f2cef67af5a95f9d49e`; bundled Z3 identifies as 4.8.11.0. It includes the then-modified tracked `proj/autocellgen-MR/src/main.cpp` (SHA-256 `ddf0d9eaeb1b812b8ed7c8079602e219d28d23cade68169b095e0bd7b2d97990`), so the archive is not represented by the Git commit alone.

The frozen context is currently `/home/duhaochen/AI-Core-Workshop/tmp/acg-cellgen-build-20261117/context` and contains only `source.tar.gz`, `cmake.tar.gz`, and `klayout.deb`. For the same checkout state the source archive can be recreated from the checkout root with:

```sh
git ls-files -z proj/autocellgen-MR tools/z3 | LC_ALL=C sort -z | \
  tar --null --no-recursion --files-from=- --format=gnu --sort=name \
    --mtime='UTC 1970-01-01' --owner=0 --group=0 --numeric-owner -cf - | \
  gzip -n > source.tar.gz
sha256sum source.tar.gz
```

Run `containers/acg-cellgen/build.sh /absolute/path/to/context` with rootless Podman. It validates the three hashes, refuses extra context entries and authenticated proxy URLs, and mounts a public CA bundle as an ephemeral build secret. Set `ACG_PUBLIC_CA_BUNDLE` if `/etc/ssl/certs/ca-bundle.crt` is unavailable. The builder uses host networking for the machine's loopback proxy; use a trusted build host. Never include credentials in the context or logs. Ubuntu repository signatures and the source hashes remain checked.

Only distribute and consume a published image by an immutable registry digest (`registry.example/repository@sha256:<registry-manifest-digest>`). A local tag or image ID is not a registry manifest digest, and this build does not push or publish an image.

The baseline image compiled native Z3 and AutoCellGen successfully and passed rootless network-disabled version and CLI probes; see the validation record below. The KLayout package and tool versions alone do not establish a functioning physical-verification flow.

## Separate SKY130 overlay

The subsequent SKY130 PV integration is a separate offline overlay, not part of the frozen source archive. `build-sky130.sh` takes a local base image ID (`sha256:` plus 64 hexadecimal digits) and an isolated context containing only the three files below. It verifies those hashes and the three original source files before applying the patch with fuzz disabled; the base source checkout is untouched.

- `scripts/acg_cellgen/patches/sky130_backend.patch`: `9b13e45efa040a00a4e0168effea56eb6a9129d5ca01a83208d9dc523c184321`.
- `scripts/acg_cellgen/pv_sky130.py`: `cc2d610d9c0b81a767c1e42f72a40a20bb101d83f32a6610a03047b548044b07`.
- `scripts/acg_cellgen/decks/check_single_top.rb`: `ee9a8a539e4422f92f5f7c96f7c9c6d85cc3ecedd8cb6c1e5437a22d25e55b12`.

The overlay supplies the driver and top-cell check only; an administrator must separately provide an approved, hash-pinned profile, PDK, DRC and LVS decks. See `scripts/acg_cellgen/patches/README.md` for required profile fields, supported reference syntax, and scope. The available open-PDK checks are not foundry signoff and do not perform RC extraction. GF180 and SKY130 remain independent profiles. The earlier overlay has not been built or tested in this image.

The native GF180 PV profile has a machine-specific default PDK path; set `AUTOCELLGEN_PV_GF180_ROOT` to the independently provisioned PDK when using it. This image does not bundle the GF180 PDK or certify a strict GF180 PV run. At runtime `/work` must be a writable mounted directory or tmpfs for the unprivileged UID 65534.

The initial build on river spent over 15 minutes downloading signed Ubuntu packages before reaching native compilation; `build4.log` and `build4.time` retain its later failure. Earlier attempts failed on proxy connectivity and then CA access; the current recipe uses host networking and an ephemeral public CA mount. No registry image digest has been published.

`sky130-overlay-manifest.json` records the separately pinned PV overlay and its source preimages. The inventories `geometry-experimental-inventory.json` and `char-pex-inventory.json` record observed assets only; neither is an executable build recipe or evidence that these inputs were included in the image. The geometry phase 2 owner reports full DRC/LVS failure; do not promote it as a production overlay. The characterization and extraction tools require separately pinned Python 3.9 and 3.12 environments and additional PDK/tool inputs, which this base image does not supply. Recheck hashes and owner status before freezing any later overlay.

A second, separate SKY130 PV overlay inventory and recipe (`sky130-overlay-v2-manifest.json`, `Containerfile.sky130-v2`, `build-sky130-v2.sh`) pin the later two-deck integration and FEOL deck. The original overlay remains frozen at its earlier hashes. The v2 overlay is built and import-probed; the earlier overlay is not built here; the v2 profile must explicitly bind the FEOL deck along with its other pinned assets.

Build attempt 4 completed after 1831.32 seconds with exit 1 because CMake 3.16 could not locate the installed Python 3 interpreter. The recipe now supplies `/usr/bin/python3` explicitly; a retry uses the cached package layers. Check its receipt and probes before using the image.

Retry 5 completed after 535.55 seconds with exit 2 during Z3 code generation because the minimal Ubuntu Python installation lacked `distutils.sysconfig`. The recipe now adds the snapshot-pinned `python3-distutils` package in its own layer; retry 6 completed successfully. The image is not validated by these failed attempts.

## Observed container validation

Retry 6 completed in 683.12 seconds with exit 0. Its local image ID is `9039ba12c4706a301725ba2a5be2974dc554222614155cda2c326126511e23d7`, with local manifest digest `sha256:76bd31d7b42e5cb313d73b0eba2bd937ff547d551301c36835df500f082072fa`. The v2 PV overlay completed in 1.17 seconds, local ID `412b8b51f1d635cea96e970e50e5c72a5bd3047c23ff71c64de68b5cd57bdfe4`, local manifest digest `sha256:a187ff401e63abab7ad44789610cd13fdc66d6d16f7e87bfd238d7a503466089`. These are local artifacts and have not been published; registry distribution requires its own verified digest.

Read-only, network-disabled probes ran as UID 65534: CMake 3.16.9, KLayout 0.30.5 and Z3 API version 4.8.11.0; `autocell --help` succeeded. Ten LEF golden and fail-closed tests passed using image KLayout in 48.81 seconds. A separate SKY130 inverter generation smoke returned process code 0 but logged a missing GDS converter and rejected the output, so it is not a generation pass.

The first three official golden PV tests used a profile intended for a different generated reference and failed LVS despite zero DRC markers. The actual official teaching-cell reference requires substrate `VNB` and a `1e-6` reference scale. A separately frozen profile with those explicit values passed open-PDK DRC and LVS for INV, NAND2 and XOR3; a deliberately altered transistor connection failed LVS. The receipt binds image identity, profile, original and normalized reference hashes, GDS hashes and timings. Both the initial failed runs and corrected runs remain in the evidence directory. These checks are open-PDK coverage, not foundry signoff.

A separate generation overlay (`Containerfile.generation`, `build-generation.sh`) pins gdstk 0.9.61 wheel SHA-256 `3b49ff5e43764783d2053b129fe1eac152910e2d062dfc2fd2408c9b91a043d5` and NumPy 1.26.4 wheel SHA-256 `ffa75af20b44f8dba823498024771d5ac50620e6915abac414251bd971b4529f`. Its working directory lets the frozen binary find the bundled converter. Local image ID `df6f524afda1ae01bbea9011ad3ddcc53b89b08357f6d244db1f96d4a143ff96`, local manifest digest `sha256:7d91e257c9fcf3f9fad4f779c29f928b2e5616a0c9cd4d6bcfc7d632fba7ef8a`; no registry publication occurred. A generated inverter GDS was independently read by KLayout (one top cell, 42 shapes); this establishes generation and file format, not physical validity. The generated baseline inverter failed open-PDK DRC with 201 markers and failed LVS (18.24 seconds, exit 2); the retained summary is `work/generated-inv/pv_summary.json` under the PV evidence directory.

Build and probe logs, image-inspect JSON, and timings are in `/home/duhaochen/AI-Core-Workshop/tmp/acg-cellgen-build-20261117/`; official-golden PV input hashes, frozen profiles, logs and work outputs are in `/home/duhaochen/AI-Core-Workshop/evidence/acg-container-pv-v2/`. Full foundry signoff and the separate characterization/PEX dependencies are outside this image.

The generation overlay's public wheel inputs are [gdstk 0.9.61 for CPython 3.10](https://files.pythonhosted.org/packages/0b/d5/186a52e780bfea0d1da1d01d9fdde8e2b26837698d42447b42d7fd4f5a90/gdstk-0.9.61-cp310-cp310-manylinux2014_x86_64.manylinux_2_17_x86_64.whl) and [NumPy 1.26.4 for CPython 3.10](https://files.pythonhosted.org/packages/4b/d7/ecf66c1cd12dc28b4040b15ab4d17b773b87fa9d29ca16125de01adb36cd/numpy-1.26.4-cp310-cp310-manylinux_2_17_x86_64.manylinux2014_x86_64.whl). Place only these exact verified bytes in a context as `gdstk.whl` and `numpy.whl`; `build-generation.sh` checks both before an offline build. The fixed working directory is part of the converter contract; changing it can recreate the zero-exit/missing-GDS failure.
