#!/bin/bash
# usage: run_eval.sh <label> <model> <out.json[l]> [--passes N] [--mode M] [--fault F] [--general 0|1]
#                    [--data-dir /data/staging] [--context-tokens N] [--items W] [--rerun ids] [--tokenize]
# Pipes the harness (with the question list embedded) into a fresh container of the NEW image on the staging host.
# Staging only: the data dir must be /data/staging or below; the data volume is mounted read-only.
# Needs ASK_EVAL_HOST, ASK_EVAL_SSH_KEY, ASK_EVAL_IMAGE, ASK_EVAL_DATA. ASK_CHARS_PER_TOKEN is passed through.
# Optional: ASK_EVAL_MODEL_URL (loopback http://127.0.0.1:<port>/v1 only) and ASK_EVAL_MODEL_NAME set ASK_GEMMA_URL / ASK_GEMMA_MODEL in the container.
# The remote shell must be bash: values are quoted with printf %q.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

usage() { sed -n 2,6p "$0" >&2; exit 2; }
[ "$#" -ge 3 ] || usage
LABEL="$1"; MODEL="$2"; OUT="$3"; shift 3

PASSES=""; MODE=""; FAULT=""; GENERAL="1"; DATA_DIR="/data/staging"; CTX="32768"; ITEMS=""; RERUN=""; TOKENIZE=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --tokenize) TOKENIZE=1; shift ;;
    --passes|--mode|--fault|--general|--data-dir|--context-tokens|--items|--rerun)
      [ "$#" -ge 2 ] || usage
      case "$1" in
        --passes) PASSES="$2" ;;
        --mode) MODE="$2" ;;
        --fault) FAULT="$2" ;;
        --general) GENERAL="$2" ;;
        --data-dir) DATA_DIR="$2" ;;
        --context-tokens) CTX="$2" ;;
        --items) ITEMS="$2" ;;
        --rerun) RERUN="$2" ;;
      esac
      shift 2 ;;
    *) usage ;;
  esac
done

for v in ASK_EVAL_HOST ASK_EVAL_SSH_KEY ASK_EVAL_IMAGE ASK_EVAL_DATA; do
  [ -n "${!v:-}" ] || { echo "run_eval.sh: $v is not set" >&2; exit 2; }
done
case "$DATA_DIR" in
  *[!A-Za-z0-9_./-]*) echo "run_eval.sh: --data-dir has characters outside [A-Za-z0-9_./-]" >&2; exit 2 ;;
  *..*) echo "run_eval.sh: --data-dir must not contain '..'" >&2; exit 2 ;;
  /data/staging|/data/staging/*) ;;
  *) echo "run_eval.sh: --data-dir must be /data/staging or below (staging only)" >&2; exit 2 ;;
esac
case "$GENERAL" in 0|1) ;; *) echo "run_eval.sh: --general must be 0 or 1" >&2; exit 2 ;; esac
case "$CTX" in ''|*[!0-9]*) echo "run_eval.sh: --context-tokens must be a number" >&2; exit 2 ;; esac
case "${ASK_CHARS_PER_TOKEN:-3.2}" in
  ''|*[!0-9.]*) echo "run_eval.sh: ASK_CHARS_PER_TOKEN must match [0-9.]+" >&2; exit 2 ;;
esac
MODEL_URL="${ASK_EVAL_MODEL_URL:-}"; MODEL_NAME="${ASK_EVAL_MODEL_NAME:-}"
if [ -n "$MODEL_URL" ] && ! [[ "$MODEL_URL" =~ ^http://127\.0\.0\.1:[0-9]{2,5}/v1$ ]]; then
  echo "run_eval.sh: ASK_EVAL_MODEL_URL must match ^http://127\\.0\\.0\\.1:[0-9]{2,5}/v1\$ (loopback only)" >&2; exit 2
fi
if [ -n "$MODEL_NAME" ] && ! [[ "$MODEL_NAME" =~ ^[A-Za-z0-9_.-]+$ ]]; then
  echo "run_eval.sh: ASK_EVAL_MODEL_NAME must match ^[A-Za-z0-9_.-]+\$" >&2; exit 2
fi
if { [ -z "$RERUN" ] || [ "$TOKENIZE" = 1 ]; } && [ -e "$OUT" ]; then
  echo "run_eval.sh: $OUT already exists; refusing to overwrite (use --rerun to append)" >&2; exit 2
fi

# shell-quote only when needed, so plain values (ids with commas, model names) stay readable
q() { case "$1" in ''|*[!A-Za-z0-9_.,:+/-]*) printf '%q' "$1" ;; *) printf '%s' "$1" ;; esac; }
HARNESS_ARGS="--label $(q "$LABEL") --model $(q "$MODEL")"
if [ "$TOKENIZE" = 1 ]; then
  HARNESS_ARGS="$HARNESS_ARGS --tokenize"
else
  [ -z "$MODE" ] || HARNESS_ARGS="$HARNESS_ARGS --mode $(q "$MODE")"
  [ -z "$PASSES" ] || HARNESS_ARGS="$HARNESS_ARGS --passes $(q "$PASSES")"
  [ -z "$FAULT" ] || HARNESS_ARGS="$HARNESS_ARGS --fault $(q "$FAULT")"
  [ -z "$ITEMS" ] || HARNESS_ARGS="$HARNESS_ARGS --items $(q "$ITEMS")"
  [ -z "$RERUN" ] || HARNESS_ARGS="$HARNESS_ARGS --rerun $(q "$RERUN")"
fi

MODEL_ENV=""
[ -z "$MODEL_URL" ] || MODEL_ENV="$MODEL_ENV -e ASK_GEMMA_URL=$(q "$MODEL_URL")"
[ -z "$MODEL_NAME" ] || MODEL_ENV="$MODEL_ENV -e ASK_GEMMA_MODEL=$(q "$MODEL_NAME")"

REMOTE="docker run --rm -i --network host -e ASK_DATA_DIR=$DATA_DIR -e ASK_GENERAL=$GENERAL -e ASK_CONTEXT_TOKENS=$CTX -e ASK_CHARS_PER_TOKEN=${ASK_CHARS_PER_TOKEN:-3.2} -e ASK_STT=off$MODEL_ENV -v $(q "$ASK_EVAL_DATA/staging"):/data/staging:ro $(q "$ASK_EVAL_IMAGE") python - $HARNESS_ARGS"

if [ -n "$RERUN" ] && [ "$TOKENIZE" = 0 ]; then
  python3 "$HERE/harness.py" --emit-program | ssh -i "$ASK_EVAL_SSH_KEY" -o ConnectTimeout=15 "$ASK_EVAL_HOST" "$REMOTE" >> "$OUT"
else
  trap 'rc=$?; [ "$rc" -eq 0 ] || rm -f "$OUT"' EXIT
  python3 "$HERE/harness.py" --emit-program | ssh -i "$ASK_EVAL_SSH_KEY" -o ConnectTimeout=15 "$ASK_EVAL_HOST" "$REMOTE" > "$OUT"
fi
echo "wrote $OUT: $(wc -l < "$OUT") lines" >&2
