#!/usr/bin/env bash
# Guarded, serialized ACG autocell container runner.
#
# Incident (2026-11-23 20:37 CST): repeated/long ACG native generation runs exhausted the host and the machine
# rebooted. Two unsafe patterns were in use: per-run `--memory=... --cgroups=disabled` (the memory limit was
# therefore ineffective) and multiple autocell containers running concurrently with per-case timeouts up to 1200 s.
#
# This guard makes every autocell run fail safe:
#   * one container at a time (flock), never parallel;
#   * effective rootless cgroup limits: --memory/--memory-swap/--pids-limit (no --cgroups=disabled);
#   * hard wall-clock timeout on the container;
#   * host memory watchdog: if MemAvailable drops below the floor, kill the container immediately;
#   * records host MemAvailable and container memory samples plus the observed peak.
#
# Usage:
#   autocell_guard.sh --workdir DIR --image IMG [--timeout 300] [--memory 8g] [--pids 256] [--floor-gib 40] \
#       [--log FILE] -- <container command...>
# Environment: XDG_RUNTIME_DIR must point at a writable podman runtime dir (default provided).
set -uo pipefail

WORKDIR=""; IMAGE=""; TIMEOUT=300; MEMORY=8g; PIDS=256; FLOOR_GIB=40; LOG=""
GRAPH=${ACG_PODMAN_GRAPH:-$HOME/.local/share/containers/storage}
RUNROOT=${ACG_PODMAN_RUNROOT:-/tmp/codex-podman-runtime/containers}
export XDG_RUNTIME_DIR=${XDG_RUNTIME_DIR:-/tmp/codex-podman-runtime}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --workdir) WORKDIR=$2; shift 2;;
    --image) IMAGE=$2; shift 2;;
    --timeout) TIMEOUT=$2; shift 2;;
    --memory) MEMORY=$2; shift 2;;
    --pids) PIDS=$2; shift 2;;
    --floor-gib) FLOOR_GIB=$2; shift 2;;
    --log) LOG=$2; shift 2;;
    --) shift; break;;
    *) echo "unknown argument: $1" >&2; exit 2;;
  esac
done
[[ -n "$WORKDIR" && -n "$IMAGE" && $# -gt 0 ]] || { echo "usage: autocell_guard.sh --workdir DIR --image IMG -- command..." >&2; exit 2; }
mkdir -p "$WORKDIR"
[[ -n "$LOG" ]] || LOG="$WORKDIR/guard.log"
: > "$LOG"

exec 9>/tmp/acg-autocell-guard.lock
if ! flock -n 9; then
  echo "another guarded autocell run is active; refusing to run in parallel" | tee -a "$LOG" >&2
  exit 3
fi

SAMPLES="$WORKDIR/memory-samples.jsonl"
: > "$SAMPLES"
STARTED=$(date +%s)
FLOOR_KIB=$((FLOOR_GIB * 1024 * 1024))

podman --root "$GRAPH" --runroot "$RUNROOT" run --rm --cidfile "$WORKDIR/container.cid" \
  --memory "$MEMORY" --memory-swap "$MEMORY" --pids-limit "$PIDS" \
  --network=none --userns=keep-id --user "$(id -u):$(id -g)" \
  --volume "$WORKDIR:/work:rw" "$IMAGE" "$@" > "$WORKDIR/run.log" 2>&1 &
PODMAN_PID=$!
CID=""
for _ in $(seq 1 100); do
  [[ -s "$WORKDIR/container.cid" ]] && { CID=$(cat "$WORKDIR/container.cid"); break; }
  kill -0 "$PODMAN_PID" 2>/dev/null || break
  sleep 0.1
done

PEAK_KIB=0
PEAK_USAGE=""
KILLED=""
while kill -0 "$PODMAN_PID" 2>/dev/null; do
  NOW=$(date +%s)
  MEM_AVAIL_KIB=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
  USAGE=""
  if [[ -n "$CID" ]]; then
    USAGE=$(podman --root "$GRAPH" --runroot "$RUNROOT" stats --no-stream --format '{{.MemUsage}}' "$CID" 2>/dev/null | head -1)
    if [[ -n "$USAGE" ]]; then
      CUR_KIB=$(python3 - "$USAGE" <<'PY' 2>/dev/null || true
import re, sys
units = {'B': 1 / 1024, 'kB': 1000 / 1024, 'KiB': 1, 'MB': 1000 ** 2 / 1024, 'MiB': 1024, 'GB': 1000 ** 3 / 1024, 'GiB': 1024 ** 2, 'TiB': 1024 ** 3}
match = re.match(r'([0-9.]+)\s*([A-Za-z]+)', sys.argv[1])
print(int(float(match.group(1)) * units.get(match.group(2), 1)) if match else 0)
PY
)
      [[ -z "$CUR_KIB" ]] && CUR_KIB=0
      if (( CUR_KIB > PEAK_KIB )); then PEAK_KIB=$CUR_KIB; PEAK_USAGE=$USAGE; fi
    fi
  fi
  printf '{"t":%s,"hostMemAvailableKiB":%s,"containerMemUsage":"%s"}\n' "$NOW" "$MEM_AVAIL_KIB" "$USAGE" >> "$SAMPLES"
  if (( MEM_AVAIL_KIB < FLOOR_KIB )); then
    KILLED="host-memory-floor"
    echo "host MemAvailable ${MEM_AVAIL_KIB}KiB below floor ${FLOOR_KIB}KiB; killing autocell container" | tee -a "$LOG" >&2
    if [[ -n "$CID" ]]; then podman --root "$GRAPH" --runroot "$RUNROOT" kill "$CID" >/dev/null 2>&1 || true; fi
    kill -TERM "$PODMAN_PID" 2>/dev/null || true
    break
  fi
  if (( NOW - STARTED > TIMEOUT )); then
    KILLED="timeout"
    echo "autocell run exceeded ${TIMEOUT}s; killing" | tee -a "$LOG" >&2
    if [[ -n "$CID" ]]; then podman --root "$GRAPH" --runroot "$RUNROOT" kill "$CID" >/dev/null 2>&1 || true; fi
    kill -TERM "$PODMAN_PID" 2>/dev/null || true
    break
  fi
  sleep 1
done
wait "$PODMAN_PID" 2>/dev/null
RC=$?
ENDED=$(date +%s)
LOW=0$(awk -F'[:,}]' '/hostMemAvailableKiB/ {gsub(/[^0-9]/,"",$3); if (min=="" || $3<min) min=$3} END {print min+0}' "$SAMPLES")
python3 - "$SAMPLES" "$LOG" "$RC" "$KILLED" "$PEAK_USAGE" "$PEAK_KIB" "$LOW" "$((ENDED-STARTED))" "$MEMORY" "$PIDS" <<'PY' > "$WORKDIR/guard-summary.json"
import json, sys
samples_path, log_path, rc, killed, peak, peak_kib, low, seconds, memory, pids = sys.argv[1:11]
with open(samples_path) as fh:
    samples = [json.loads(line) for line in fh if line.strip()]
summary = {
    'schemaVersion': 'acg.autocell-memory-guard.v1',
    'exitCode': int(rc),
    'killedReason': killed or None,
    'seconds': int(seconds),
    'containerMemoryLimit': memory,
    'pidsLimit': int(pids),
    'hostMemAvailableMinimumKiB': int(min((row['hostMemAvailableKiB'] for row in samples), default=0)),
    'containerMemoryUsagePeak': peak or None,
    'containerMemoryPeakKiB': int(peak_kib),
    'sampleCount': len(samples),
}
print(json.dumps(summary, indent=2))
PY
cp "$WORKDIR/run.log" "$LOG"
cat "$WORKDIR/guard-summary.json"
[[ "$KILLED" == "timeout" ]] && exit 124
[[ "$KILLED" == "host-memory-floor" ]] && exit 125
exit "$RC"
