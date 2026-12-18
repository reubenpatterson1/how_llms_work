#!/bin/bash
# usage: run_voice_eval.sh <label> <out.jsonl> --mode M [--answers E2.jsonl] [--fault F] [--learners N]
#                          [--voice on|off] [--duration S] [--think-s S] [--voice-mode 0|1] [--judge]
# Pipes voice_eval.py (with the question list embedded) into a fresh container of the NEW image on the staging host.
# Staging only: <data>/staging is mounted read-only; the voice key and cert are separate read-only file mounts.
# Needs ASK_EVAL_HOST, ASK_EVAL_SSH_KEY, ASK_EVAL_IMAGE, ASK_EVAL_DATA, ASK_VOICE_URL (https://<ipv4>:8450).
# The remote shell must be bash: values are quoted with printf %q. The key is never read or printed here.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"

usage() { sed -n 2,7p "$0" >&2; exit 2; }
[ "$#" -ge 2 ] || usage
LABEL="$1"; OUT="$2"; shift 2

MODE=""; ANSWERS=""; FAULT=""; LEARNERS=""; VOICE=""; DURATION=""; THINK_S=""; VOICE_MODE=""; JUDGE=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --judge) JUDGE=1; shift ;;
    --mode|--answers|--fault|--learners|--voice|--duration|--think-s|--voice-mode)
      [ "$#" -ge 2 ] || usage
      case "$1" in
        --mode) MODE="$2" ;;
        --answers) ANSWERS="$2" ;;
        --fault) FAULT="$2" ;;
        --learners) LEARNERS="$2" ;;
        --voice) VOICE="$2" ;;
        --duration) DURATION="$2" ;;
        --think-s) THINK_S="$2" ;;
        --voice-mode) VOICE_MODE="$2" ;;
      esac
      shift 2 ;;
    *) usage ;;
  esac
done
[ -n "$MODE" ] || usage

case "$VOICE_MODE" in ''|0|1) ;; *) echo "run_voice_eval.sh: --voice-mode must be 0 or 1" >&2; exit 2 ;; esac
if [ -n "$THINK_S" ] && ! [[ "$THINK_S" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
  echo "run_voice_eval.sh: --think-s must be a number" >&2; exit 2
fi
for v in ASK_EVAL_HOST ASK_EVAL_SSH_KEY ASK_EVAL_IMAGE ASK_EVAL_DATA ASK_VOICE_URL; do
  [ -n "${!v:-}" ] || { echo "run_voice_eval.sh: $v is not set" >&2; exit 2; }
done
case "$ASK_EVAL_HOST" in -*) echo "run_voice_eval.sh: ASK_EVAL_HOST must not start with '-'" >&2; exit 2 ;; esac
if ! [[ "$ASK_VOICE_URL" =~ ^https://[0-9]{1,3}(\.[0-9]{1,3}){3}:8450$ ]]; then
  echo "run_voice_eval.sh: ASK_VOICE_URL must match ^https://[0-9]{1,3}(\\.[0-9]{1,3}){3}:8450\$" >&2; exit 2
fi
if [ -e "$OUT" ]; then
  echo "run_voice_eval.sh: $OUT already exists; refusing to overwrite" >&2; exit 2
fi

# shell-quote only when needed, so plain values stay readable
q() { case "$1" in ''|*[!A-Za-z0-9_.,:+/-]*) printf '%q' "$1" ;; *) printf '%s' "$1" ;; esac; }
ARGS="--mode $(q "$MODE")"
if [ -n "$FAULT" ]; then ARGS="$ARGS --fault $(q "$FAULT")"; fi
if [ -n "$LEARNERS" ]; then ARGS="$ARGS --learners $(q "$LEARNERS")"; fi
if [ -n "$VOICE" ]; then ARGS="$ARGS --voice $(q "$VOICE")"; fi
if [ -n "$DURATION" ]; then ARGS="$ARGS --duration $(q "$DURATION")"; fi
if [ -n "$THINK_S" ]; then ARGS="$ARGS --think-s $(q "$THINK_S")"; fi
if [ -n "$VOICE_MODE" ]; then ARGS="$ARGS --voice-mode $(q "$VOICE_MODE")"; fi
if [ "$JUDGE" = 1 ]; then ARGS="$ARGS --judge"; fi
ARGS="$ARGS --voice-key /voice/voice.key --voice-cert /voice/cert.pem"

REMOTE="docker run --rm -i --network host -e ASK_DATA_DIR=/data/staging -e ASK_STT=off -e ASK_VOICE=1 -e ASK_VOICE_URL=$ASK_VOICE_URL -v $(q "$ASK_EVAL_DATA/staging"):/data/staging:ro -v $(q "$ASK_EVAL_DATA/voice.key"):/voice/voice.key:ro -v $(q "$ASK_EVAL_DATA/voice/cert.pem"):/voice/cert.pem:ro $(q "$ASK_EVAL_IMAGE") python - $ARGS"

PROGRAM_ARGS=(--emit-program)
if [ -n "$ANSWERS" ]; then PROGRAM_ARGS+=(--answers "$ANSWERS"); fi

trap 'rc=$?; [ "$rc" -eq 0 ] || rm -f "$OUT"' EXIT
python3 "$HERE/voice_eval.py" "${PROGRAM_ARGS[@]}" | ssh -i "$ASK_EVAL_SSH_KEY" -o ConnectTimeout=15 -o BatchMode=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=4 "$ASK_EVAL_HOST" "$REMOTE" > "$OUT"
echo "wrote $OUT: $(wc -l < "$OUT") lines (label $LABEL)" >&2
