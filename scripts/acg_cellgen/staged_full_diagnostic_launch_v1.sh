#!/bin/sh
set -eu
cd /home/duhaochen/website-trial-v1
NODE=/home/duhaochen/.nvm/versions/node/v24.18.0/bin/node
case "$1" in
 preflight) exec "$NODE" --experimental-transform-types --input-type=module -e 'await import("./server/app/db/repositories.ts"); console.log("IMPORT PREFLIGHT PASS")' ;;
 launch) exec /usr/bin/timeout --signal=TERM --kill-after=5s 40335s /usr/bin/taskset -c 11 "$NODE" --experimental-transform-types scripts/acg_cellgen/staged_journal_full_diagnostic_v1.ts "$2" "$3" ;;
 *) exit 2 ;;
esac
