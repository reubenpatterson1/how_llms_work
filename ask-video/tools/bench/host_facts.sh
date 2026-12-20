#!/usr/bin/env bash
set -euo pipefail

if [ $# -ne 1 ]; then
  echo "usage: host_facts.sh <out-dir>" >&2
  exit 2
fi
OUT="$1"
mkdir -p "$OUT"
F="$OUT/host-facts.txt"
DPY="${DITTO_PYTHON:-python}"
FPY="${FLASHHEAD_PYTHON:-python}"

{
  echo "python-ditto $("$DPY" -V 2>&1 || echo none)"
  echo "python-flashhead $("$FPY" -V 2>&1 || echo none)"
  echo "driver $(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n 1 || echo none)"
  echo "gpu $(nvidia-smi --query-gpu=driver_version,name,compute_cap --format=csv,noheader 2>/dev/null | head -n 1 || echo none)"
  echo "cuda $(nvidia-smi 2>/dev/null | grep -o 'CUDA Version: [0-9.]*' | head -n 1 || echo none)"
  echo "tensorrt $("$DPY" -c 'import tensorrt; print(tensorrt.__version__)' 2>/dev/null || echo none)"
  echo "ditto-commit $(git -C "${DITTO_REPO:-/nonexistent}" rev-parse HEAD 2>/dev/null || echo none)"
  echo "flashhead-commit $(git -C "${FLASHHEAD_REPO:-/nonexistent}" rev-parse HEAD 2>/dev/null || echo none)"
  echo "engines-sha256 $(sha256sum "${DITTO_DATA_ROOT_TRT:-/nonexistent}/SHA256SUMS" 2>/dev/null || echo none)"
  echo "bench-commit $(for t in /mnt/video/bench/bench-*.tar; do [ -f "$t" ] && git get-tar-commit-id < "$t" && break; done 2>/dev/null || echo unknown)"
  echo "flashhead-lossy-accel ${FLASHHEAD_LOSSY_ACCEL:-unset}"
  echo "recorded $(date -u +%F)"
} > "$F"

"$DPY" -m pip freeze > "$OUT/requirements-ditto.lock.txt" 2>/dev/null || true
"$FPY" -m pip freeze > "$OUT/requirements-flashhead.lock.txt" 2>/dev/null || true
echo "wrote $F"
