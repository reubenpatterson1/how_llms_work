#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

for v in BENCH_OUT BENCH_SOURCE BENCH_CLIPS; do
  if [ -z "${!v:-}" ]; then
    echo "missing required environment variable: $v" >&2
    exit 2
  fi
done

MODELS="${BENCH_MODELS:-ditto/trt ditto/pytorch flashhead/lite flashhead/pro}"
MODES="${BENCH_MODES:-offline online}"
CONC="${BENCH_CONCURRENCY:-1 2 3}"
ENCODER="${BENCH_ENCODER:-1}"
FPS="${BENCH_FPS:-25}"
TOOLPY="${BENCH_PYTHON:-python3}"

echo "env FLASHHEAD_LOSSY_ACCEL=${FLASHHEAD_LOSSY_ACCEL:-unset}"

for mv in $MODELS; do
  m="${mv%%/*}"
  v="${mv#*/}"
  case "$m" in
    ditto) py="${DITTO_PYTHON:-$TOOLPY}" ;;
    flashhead) py="${FLASHHEAD_PYTHON:-$TOOLPY}" ;;
    *) py="$TOOLPY" ;;
  esac
  for mode in $MODES; do
    for c in $CONC; do
      busy="$(nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader 2>/dev/null || true)"
      waited=0
      while [ -n "$busy" ] && [ "$waited" -lt 30 ]; do
        sleep 1
        waited=$((waited + 1))
        busy="$(nvidia-smi --query-compute-apps=pid,process_name --format=csv,noheader 2>/dev/null || true)"
      done
      if [ -n "$busy" ]; then
        echo "error: GPU still in use after 30 s before $mv $mode c$c (kill stray python processes):" >&2
        echo "$busy" >&2
        exit 3
      fi
      echo "run: $mv $mode c$c"
      if ! "$py" "$HERE/run.py" --model "$m" --variant "$v" --mode "$mode" \
          --concurrency "$c" --clips "$BENCH_CLIPS" --source "$BENCH_SOURCE" \
          --out "$BENCH_OUT"; then
        echo "run failed: $mv $mode c$c (continuing)"
      fi
    done
  done
done

if [ "$ENCODER" = "1" ]; then
  for c in $CONC; do
    "$TOOLPY" "$HERE/encode_probe.py" --concurrency "$c" --seconds 45 \
      --fps "$FPS" --out "$BENCH_OUT" || echo "encoder probe failed: c$c (continuing)"
  done
fi

"$TOOLPY" "$HERE/evaluate.py" "$BENCH_OUT/results.jsonl"
