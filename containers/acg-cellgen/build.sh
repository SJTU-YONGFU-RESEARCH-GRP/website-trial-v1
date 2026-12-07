#!/usr/bin/env bash
set -euo pipefail
# Context must contain only these three frozen, public inputs.
if [ "$#" -ne 1 ]; then echo 'usage: build.sh /absolute/path/to/frozen-context' >&2; exit 2; fi
context=$(realpath "$1")
script_dir=$(cd "$(dirname "$0")" && pwd)
[ -f "$context/source.tar.gz" ] && [ -f "$context/cmake.tar.gz" ] && [ -f "$context/klayout.deb" ] || { echo 'missing frozen public input' >&2; exit 1; }
echo '5a9b63b57a9f67d038308ad57fc9009ac9c0968497c30d4046e9278e5c99b840  '"$context/source.tar.gz" | sha256sum -c -
echo '96d79367dcafb47d606573a4687021d3cb18dd53d83458fc1d6d9c89bf31b553  '"$context/cmake.tar.gz" | sha256sum -c -
echo '18235fb899620079b2ab449f92908cbb53d921456ae09438ca722570cd154f87  '"$context/klayout.deb" | sha256sum -c -
# Refuse extra context files, so secrets are never accidentally included.
for f in "$context"/* "$context"/.[!.]* "$context"/..?*; do
  [ -e "$f" ] || continue
  case "${f##*/}" in source.tar.gz|cmake.tar.gz|klayout.deb) [ -f "$f" ] && [ ! -L "$f" ] || exit 1;; *) echo 'unexpected context entry' >&2; exit 1;; esac
done
# Do not forward authenticated proxy URLs to the builder.
python3 - <<'PYPROXY'
import os, sys, urllib.parse
for key in ('http_proxy', 'https_proxy', 'HTTP_PROXY', 'HTTPS_PROXY'):
    value = os.environ.get(key)
    if value:
        url = urllib.parse.urlsplit(value)
        if url.username or url.password:
            sys.exit('authenticated proxies are not allowed in this build')
PYPROXY
ca_bundle=${ACG_PUBLIC_CA_BUNDLE:-/etc/ssl/certs/ca-bundle.crt}
[ -r "$ca_bundle" ] || { echo 'public CA bundle unavailable' >&2; exit 1; }
podman build --secret "id=hostca,src=$ca_bundle" --network=host --format docker --tag localhost/acg-cellgen:build -f "$script_dir/Containerfile" "$context"
