#!/usr/bin/env bash
# Run by a human on the speech host: health check plus one render to a local WAV.
set -euo pipefail
umask 077

ROOT=${ASK_VOICE_ROOT:-/mnt/qwen/tts}

if ! [ -t 0 ]; then
  echo "smoke.sh: run this from a terminal" >&2
  exit 2
fi
if [ $# -ne 2 ] || [ "$1" != "--bind" ] || ! [[ "$2" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}:8450$ ]]; then
  echo "usage: smoke.sh --bind <ip>:8450" >&2
  exit 2
fi
bind=$2

echo "This renders one short clip with the real voice key and writes a WAV under ${TMPDIR:-/tmp}."
printf 'Type yes to continue: '
read -r answer
[ "$answer" = "yes" ] || { echo "aborted"; exit 1; }

health=$(curl -sS --max-time 10 --fail --cacert "$ROOT/tls/cert.pem" "https://$bind/healthz")
[ "$health" = "ok" ] || { echo "smoke.sh: healthz did not return ok" >&2; exit 1; }
echo "healthz: ok"

hdr=$(mktemp "${TMPDIR:-/tmp}/ask-voice-hdr.XXXXXX")
resp=$(mktemp "${TMPDIR:-/tmp}/ask-voice-resp.XXXXXX")
trap 'rm -f "$hdr" "$resp"' EXIT
chmod 600 "$hdr" "$resp"
key=$(<"$ROOT/secrets/voice.key")
printf 'X-Voice-Key: %s\n' "$key" > "$hdr"
unset key

ts=$(date -u +%Y%m%dT%H%M%SZ)
wav="${TMPDIR:-/tmp}/ask-voice-smoke-$ts.wav"
curl -sS --max-time 60 --fail --cacert "$ROOT/tls/cert.pem" -X POST "https://$bind/v1/render" \
  -H "Content-Type: application/json" -H "@$hdr" -D "$resp" -o "$wav" \
  -d '{"text":"This is a short test of the speech service.","voice":"reuben","style":"teacher_warm"}'

tr -d '\r' < "$resp" | grep -i '^X-Audio-Seconds:' || echo "X-Audio-Seconds: (missing)"
nvidia-smi --query-gpu=index,memory.used --format=csv
echo "Listen, then delete it: rm $wav"
