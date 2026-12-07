# Experimental wire-union-v2 image

This is an opt-in local experiment extending the immutable via-plan-v2 image
`sha256:44122268c1424977b827c42f4dc512a13e0e1b8c94cd216b8b16d52bf50ac91b`.
It does not change the default runtime or certify cells for placement, routing,
ESD, foundry signoff, or public use. The five exact incremental patches and
final source/test hashes are checked by the Containerfile. Frozen snapshot
SHA256SUMS SHA-256: `1f3da0e4f00de843eb70fe7530ff2f98ec1d8b0a5f8f26e777a0cf4938f85ed6`.

Boost.Polygon is header-only. The offline input archive is not checked into the
repository: `boost-devel-1.75.0-13.el9_7-headers.tar.gz`, SHA-256
`6c0d720ea5c6028f141f963d798ec0aa0583ed15fcf9a6292105863aa419fc07`.
It was produced from the river host's installed RHEL package
`boost-devel-1.75.0-13.el9_7.x86_64`; `rpm -V boost-devel` reported no file
mismatches (the local RPM key warning remains). It is a frozen snapshot of
installed package files, not a separately authenticated upstream RPM.
Archive creation used GNU tar with sorted entries, epoch mtime, numeric root
ownership and `gzip -n -1` over `/usr/include/boost`. The complete header tree
is captured so transitive includes are pinned as well. Preserve the archive and
verify the hash before each build; do not substitute local host headers.

Example with the exact base already in the isolated rootless local store:

```sh
mkdir -p /tmp/acg-wire-context
cp Containerfile *.patch make_config.py /tmp/acg-wire-context/
cp /path/to/boost-devel-1.75.0-13.el9_7-headers.tar.gz /tmp/acg-wire-context/
cd /tmp/acg-wire-context
HOME=/tmp/codex-podman-runtime XDG_RUNTIME_DIR=/tmp/codex-podman-runtime \
  podman --root /home/duhaochen/.local/share/containers/storage \
  --runroot /tmp/codex-podman-runtime/containers build --network=none \
  --format=oci -t localhost/acg-wire-union-v2:experimental -f Containerfile .
```

Build, tool probes, and fresh-run results belong in the separate evidence
folder `/home/duhaochen/AI-Core-Workshop/evidence/acg-wire-union-v2-image/`.
No registry push is performed by this recipe.

The tracked test helper `make_config.py` is copied at its original root-relative path; its Git blob is `d642c79930195cdbfde9beeb16bbab4d9bca758c` and SHA-256 is `475e653a68871374fae5b753445a79323c1f56afdd1d1e32295b0fb67b771caa`.

The Boost license from the installed package is retained as
`BOOST-LICENSE.txt`. The existing local image is experimental and has not been
published; any distribution must preserve the applicable notices.

The local offline build completed with CMake 3.16.9, Z3 4.8.11 and KLayout
0.30.5, and 25/25 native CTests passed. Its local image ID is
`34f5b06aeb0073985b15fe79649d218c1ebfaf003055c7ce7d82616138be9fe9` and
local manifest digest is
`1c439c80c2725f48ccaef7b23a7ba596e26165ebf96c6ca75347f1b433e23162`.
Rebuild metadata can change both values. Fresh 7T/9T INV and 9T NAND/NOR
outputs were converted to LEF and read in OpenROAD; independent M1/M2 parity
checks passed for each (INV9 M2 was empty on both sides). Independent strict exact-pin LVS and both open-PDK DRC decks passed for all
four fresh outputs with zero markers. The cross-verified receipt and raw reports
are in the evidence folder; these do not establish row compatibility, routing
access, full-library closure, or foundry signoff.
