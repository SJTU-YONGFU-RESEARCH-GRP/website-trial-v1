# Experimental SKY130 via-plan-v2 image

This opt-in recipe extends the local strict pin-binding image with source changes
for the 7T/9T single-inverter research experiment. It does not alter the default
image or enable public execution. Its base image is the exact local image ID in
`Containerfile`; it must already exist in the chosen rootless Podman storage.
The base was built from the frozen AutoCellGen native source based on revision
`561cbcf3cec21d78a9747f2cef67af5a95f9d49e`, including the explicitly
exported then-modified tracked `main.cpp` recorded in `docs/acg-cellgen-build.md`,
and includes strict named-port and pin-binding checks. Its site30 source
hashes are checked before the four frozen patches are applied. The final source
and test hashes are checked against the `via-plan-v2-snapshot` manifest. Flat
paths in `altdiff.patch` are mapped to the source tree when applying that patch;
the original patch bytes are retained and checked first.

Example using the isolated rootless store used for the evidence (substitute only
if the same base image is present):

```sh
cd containers/acg-cellgen/via-plan-v2
HOME=/tmp/codex-podman-runtime XDG_RUNTIME_DIR=/tmp/codex-podman-runtime \
  podman --root /home/duhaochen/.local/share/containers/storage \
  --runroot /tmp/codex-podman-runtime/containers build --network=none \
  --format=oci -t localhost/acg-via-plan-v2:experimental -f Containerfile .
```

Frozen incremental via patch SHA-256:
`d2ab7c2b00db53b05381dc89edc3045df7c1345af6e2da198554a6790cfee109`.
Source snapshot `SHA256SUMS` SHA-256:
`1274280f548e0112d7b7acc8fd49bb2ef203712c7ccc85106f38c81ee5019ec3`.
The documented local build produced image ID
`44122268c1424977b827c42f4dc512a13e0e1b8c94cd216b8b16d52bf50ac91b`
and local manifest digest
`e0042a63b5774006dc176e3ab8f895d8239087e726d04bbf2ba35d6a590b75ac`;
rebuild IDs can vary with build metadata. Full logs and fresh generation, LEF,
and open-deck strict PV receipts are under
`/home/duhaochen/AI-Core-Workshop/evidence/acg-via-plan-v2-image/` on river.
The two configurations differ only in track count; both are isolated research
inverter checks, with no row compatibility, pin-access, or foundry signoff claim.
