#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -ne 2 ]; then echo 'usage: build-sky130.sh BASE_IMAGE_ID /absolute/path/to/context' >&2; exit 2; fi
base=$1
[[ "$base" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'base must be an immutable local image ID' >&2; exit 1; }
context=$(realpath "$2")
script_dir=$(cd "$(dirname "$0")" && pwd)
for f in "$context"/* "$context"/.[!.]* "$context"/..?*; do
  [ -e "$f" ] || continue
  case "${f##*/}" in sky130_backend.patch|pv_sky130.py|check_single_top.rb) [ -f "$f" ] && [ ! -L "$f" ] || exit 1;; *) echo 'unexpected context entry' >&2; exit 1;; esac
done
printf '%s  %s\n' 9b13e45efa040a00a4e0168effea56eb6a9129d5ca01a83208d9dc523c184321 "$context/sky130_backend.patch" cc2d610d9c0b81a767c1e42f72a40a20bb101d83f32a6610a03047b548044b07 "$context/pv_sky130.py" ee9a8a539e4422f92f5f7c96f7c9c6d85cc3ecedd8cb6c1e5437a22d25e55b12 "$context/check_single_top.rb" | sha256sum -c -
podman build --network=none --format docker --build-arg "BASE_IMAGE=$base" --tag localhost/acg-cellgen:sky130 -f "$script_dir/Containerfile.sky130" "$context"
