#!/usr/bin/env bash
set -euo pipefail

for v in DITTO_REPO DITTO_DATA_ROOT_TRT; do
  if [ -z "${!v:-}" ]; then
    echo "missing required environment variable: $v" >&2
    exit 2
  fi
done

cap="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -n 1 | tr -d '[:space:]')"
if [ "$cap" != "8.9" ]; then
  echo "expected an sm_89 GPU (compute_cap 8.9), found: ${cap:-none}" >&2
  exit 3
fi

if [ -d "$DITTO_DATA_ROOT_TRT" ] && [ -n "$(ls -A "$DITTO_DATA_ROOT_TRT")" ]; then
  echo "refusing to overwrite existing engines in DITTO_DATA_ROOT_TRT" >&2
  exit 4
fi

start="$(date +%s)"
(cd "$DITTO_REPO" && "${DITTO_PYTHON:-python}" scripts/cvt_onnx_to_trt.py \
  --onnx_dir "$DITTO_REPO/checkpoints/ditto_onnx" --trt_dir "$DITTO_DATA_ROOT_TRT")
expected="${DITTO_TRT_ENGINE_COUNT:-12}"
found="$(find "$DITTO_DATA_ROOT_TRT" -maxdepth 1 -name '*.engine' | wc -l | tr -d '[:space:]')"
if [ "$found" != "$expected" ]; then
  echo "expected $expected TensorRT engines in $DITTO_DATA_ROOT_TRT, found $found (a build failed; see the log, then rm -rf the dir and retry)" >&2
  exit 5
fi
(cd "$DITTO_DATA_ROOT_TRT" && sha256sum *.engine > SHA256SUMS)
echo "rebuilt in $(( $(date +%s) - start )) s"
