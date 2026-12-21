#!/usr/bin/env bash
# Run by a human on the video host: health check plus the idle loop fetch.
set -euo pipefail
umask 077

ROOT=${ASK_VIDEO_ROOT:-/mnt/video}

if ! [ -t 0 ]; then
  echo "smoke.sh: run this from a terminal" >&2
  exit 2
fi
if [ $# -ne 2 ] || [ "$1" != "--bind" ] || ! [[ "$2" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}:8460$ ]]; then
  echo "usage: smoke.sh --bind <ip>:8460" >&2
  exit 2
fi
bind=$2

echo "This fetches the idle loop with the real video key and checks it."
printf 'Type yes to continue: '
read -r answer
[ "$answer" = "yes" ] || { echo "aborted"; exit 1; }

health=$(curl -sS --max-time 10 --fail --cacert "$ROOT/tls/cert.pem" "https://$bind/healthz")
[ "$health" = "ok" ] || { echo "smoke.sh: healthz did not return ok" >&2; exit 1; }
echo "healthz: ok"

hdr=$(mktemp "${TMPDIR:-/tmp}/ask-video-hdr.XXXXXX")
idle=$(mktemp "${TMPDIR:-/tmp}/ask-video-idle.XXXXXX")
trap 'rm -f "$hdr" "$idle"' EXIT
chmod 600 "$hdr" "$idle"
key=$(<"$ROOT/secrets/video.key")
printf 'X-Video-Key: %s\n' "$key" > "$hdr"
unset key

curl -sS --max-time 60 --fail --cacert "$ROOT/tls/cert.pem" -H "@$hdr" -o "$idle" "https://$bind/v1/idle?identity=reuben"
codec=$(ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0 "$idle")
bytes=$(wc -c < "$idle" | tr -d ' ')
echo "idle: $codec $bytes bytes"
rm -f "$hdr" "$idle"

procs=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader || true)
if [ -n "$procs" ]; then n=$(printf '%s\n' "$procs" | wc -l | tr -d ' '); else n=0; fi
echo "gpu processes: $n"
[ -z "$procs" ] || printf '%s\n' "$procs"

if [ "$codec" != "h264" ] || [ "$bytes" -gt 1048576 ]; then
  echo "smoke.sh: idle loop must be h264 and at most 1048576 bytes" >&2
  exit 1
fi
