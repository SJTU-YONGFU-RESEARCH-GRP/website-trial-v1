#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -ne 2 ]; then echo 'usage: build-sky130.sh BASE_IMAGE_ID /absolute/path/to/context' >&2; exit 2; fi
base=$1
[[ "$base" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'base must be an immutable local image ID' >&2; exit 1; }
context=$(realpath "$2")
script_dir=$(cd "$(dirname "$0")" && pwd)
for f in "$context"/* "$context"/.[!.]* "$context"/..?*; do
  [ -e "$f" ] || continue
  case "${f##*/}" in sky130_backend.patch|pv_sky130.py|check_single_top.rb|sky130A-feol.lydrc) [ -f "$f" ] && [ ! -L "$f" ] || exit 1;; *) echo 'unexpected context entry' >&2; exit 1;; esac
done
printf '%s  %s\n' 730fea0acaeef940fc0c9e8c26407b593bc884ec16a917e19182b83df10f617d "$context/sky130_backend.patch" f220c9c5d9da3fa3a8fb22f98f025a6fbfa74de85714f1f21849aadb7311ae1e "$context/pv_sky130.py" ee9a8a539e4422f92f5f7c96f7c9c6d85cc3ecedd8cb6c1e5437a22d25e55b12 "$context/check_single_top.rb" efa5c6c99d43d7311219f4ca62e8ae27d726f816aa967941eac5dffe4d0b7f30 "$context/sky130A-feol.lydrc" | sha256sum -c -
podman build --network=none --format docker --build-arg "BASE_IMAGE=$base" --tag localhost/acg-cellgen:sky130-v2 -f "$script_dir/Containerfile.sky130-v2" "$context"
