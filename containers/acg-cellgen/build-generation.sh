#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -ne 2 ]; then echo 'usage: build-generation.sh BASE_IMAGE_ID /absolute/path/to/context' >&2; exit 2; fi
base=$1
[[ "$base" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'base must be an immutable local image ID' >&2; exit 1; }
context=$(realpath "$2")
script_dir=$(cd "$(dirname "$0")" && pwd)
for f in "$context"/* "$context"/.[!.]* "$context"/..?*; do
  [ -e "$f" ] || continue
  case "${f##*/}" in gdstk.whl|numpy.whl) [ -f "$f" ] && [ ! -L "$f" ] || exit 1;; *) echo 'unexpected context entry' >&2; exit 1;; esac
done
printf '%s  %s\n' 3b49ff5e43764783d2053b129fe1eac152910e2d062dfc2fd2408c9b91a043d5 "$context/gdstk.whl" ffa75af20b44f8dba823498024771d5ac50620e6915abac414251bd971b4529f "$context/numpy.whl" | sha256sum -c -
podman build --network=none --format docker --build-arg "BASE_IMAGE=$base" --tag localhost/acg-cellgen:generation -f "$script_dir/Containerfile.generation" "$context"
