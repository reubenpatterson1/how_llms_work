#!/usr/bin/env bash
# Run by a human on the speech host. Never enables, starts, stops or restarts the service.
set -euo pipefail

ROOT=${ASK_VOICE_ROOT:-/mnt/qwen/tts}
UNIT_DIR=${ASK_VOICE_UNIT_DIR:-/etc/systemd/system}

usage() {
  echo "usage: install.sh --sha <sha> --archive <tar> --gpu <n> --bind <ipv4>:8450 --revision <hex40> [--force-busy-gpu]" >&2
  exit 2
}

if ! [ -t 0 ]; then
  echo "install.sh: run this from a terminal" >&2
  exit 2
fi

if [ "$(id -u)" = "0" ]; then
  echo "install.sh: run as the service user, not root" >&2
  exit 2
fi

if [ "$(id -un)" != "ec2-user" ]; then
  echo "install.sh: the unit template hard-codes User=ec2-user and /mnt/qwen/tts; run as ec2-user" >&2
  exit 2
fi

sha="" archive="" gpu="" bind="" revision="" force_busy=0
while [ $# -gt 0 ]; do
  if [ "$1" = "--force-busy-gpu" ]; then force_busy=1; shift; continue; fi
  [ $# -ge 2 ] || usage
  case "$1" in
    --sha) sha=$2 ;;
    --archive) archive=$2 ;;
    --gpu) gpu=$2 ;;
    --bind) bind=$2 ;;
    --revision) revision=$2 ;;
    *) usage ;;
  esac
  shift 2
done

[[ "$sha" =~ ^[0-9a-f]{7,40}$ ]] || { echo "install.sh: invalid --sha" >&2; exit 2; }
[[ "$gpu" =~ ^[0-9]+$ ]] || { echo "install.sh: invalid --gpu" >&2; exit 2; }
oct='(0|[1-9][0-9]{0,2})'
[[ "$bind" =~ ^[1-9][0-9]{0,2}(\.$oct){3}:8450$ ]] || { echo "install.sh: invalid --bind" >&2; exit 2; }
IFS=. read -r o1 o2 o3 o4 <<< "${bind%:*}"
for o in "$o1" "$o2" "$o3" "$o4"; do
  [ "$o" -le 255 ] || { echo "install.sh: invalid --bind" >&2; exit 2; }
done
[[ "$revision" =~ ^[0-9a-f]{40}$ ]] || { echo "install.sh: invalid --revision" >&2; exit 2; }
[ -n "$archive" ] && [ -f "$archive" ] || { echo "install.sh: archive not found" >&2; exit 2; }
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
(cd "$(dirname "$archive")" && sha256sum -c "$(basename "$archive").sha256" >/dev/null) || { echo "install.sh: archive checksum failed" >&2; exit 2; }

bind_ip=${bind%:*}
rel="$ROOT/releases/$sha"

if { [ -e "$ROOT/tls/cert.pem" ] && [ ! -e "$ROOT/tls/key.pem" ]; } || { [ ! -e "$ROOT/tls/cert.pem" ] && [ -e "$ROOT/tls/key.pem" ]; }; then
  echo "install.sh: only one of tls/cert.pem and tls/key.pem exists; resolve by hand, nothing changed" >&2
  exit 2
fi

gpu_state=$(nvidia-smi -i "$gpu" --query-gpu=index,name,memory.used,memory.total --format=csv,noheader) || { echo "install.sh: cannot query GPU $gpu with nvidia-smi" >&2; exit 2; }
nl=$'\n'
if [[ "$gpu_state" == *"$nl"* ]] || ! [[ "$gpu_state" =~ ^[0-9]+,\ [^,]+,\ ([0-9]{1,6})\ MiB,\ [0-9]+\ MiB$ ]]; then
  echo "install.sh: unexpected nvidia-smi output for GPU $gpu" >&2
  exit 2
fi
gpu_used=${BASH_REMATCH[1]}
if [ "$gpu_used" -gt 2048 ] && [ "$force_busy" != 1 ]; then
  echo "install.sh: GPU $gpu is in use ($gpu_state); pass --force-busy-gpu only if you are sure it is yours" >&2
  exit 2
fi

echo "Plan:"
echo "  root:      $ROOT"
echo "  release:   $sha (from $archive)"
echo "  gpu:       $gpu"
echo "  gpu state: $gpu_state"
echo "  gpu processes (pid, name, memory):"
nvidia-smi -i "$gpu" --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>&1 | sed 's/^/    /' || true
echo "  bind:      $bind"
echo "  revision:  $revision"
echo "  unit file: $UNIT_DIR/ask-voice.service (second confirmation before it is installed)"
echo "  This script never enables, starts, stops or restarts the service."
printf 'Type yes to continue: '
read -r answer
if [ "$answer" != "yes" ]; then
  echo "aborted; nothing changed"
  exit 1
fi

# 1. layout
changed=0
for d in voices voices/reuben secrets tls; do
  if [ ! -d "$ROOT/$d" ]; then install -d -m 700 "$ROOT/$d"; changed=1; fi
done
if [ ! -d "$ROOT/releases" ]; then install -d "$ROOT/releases"; changed=1; fi
if [ "$changed" = 1 ]; then echo "ok: directories"; else echo "unchanged: directories"; fi

# 2. extract
if [ -d "$rel" ]; then
  echo "unchanged: release $sha"
else
  tmp=$(mktemp -d "$ROOT/releases/.extract.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  tar -xf "$archive" -C "$tmp"
  [ -f "$tmp/ask-voice/voice_service/app.py" ] || { echo "install.sh: archive lacks ask-voice/voice_service/app.py" >&2; exit 2; }
  mv "$tmp" "$rel"
  trap - EXIT
  echo "ok: release $sha"
fi
[ -f "$rel/ask-voice/voice_service/app.py" ] || { echo "install.sh: release lacks ask-voice/voice_service/app.py" >&2; exit 2; }

# 3. placeholder lock
lock="$rel/ask-voice/requirements.lock.txt"
svc="$rel/ask-voice/requirements-svc.txt"
if head -n 1 "$lock" | grep -q '^# PLACEHOLDER'; then
  echo "install.sh: requirements.lock.txt is still a placeholder; commit the real lock first" >&2
  exit 3
fi

# 4. venv
cd "$ROOT"
if [ ! -x venv-svc/bin/pip ]; then
  python3.12 -m venv venv-svc
  echo "ok: venv"
else
  echo "unchanged: venv"
fi
sums=$(sha256sum "$lock" "$svc" | cut -d' ' -f1)
if [ "$(cat venv-svc/.installed 2>/dev/null || true)" = "$sums" ]; then
  echo "unchanged: packages"
else
  venv-svc/bin/pip install -r "$lock"
  venv-svc/bin/pip install -r "$svc"
  printf '%s\n' "$sums" > venv-svc/.installed
  echo "ok: packages"
fi

# 5. current symlink
target="releases/$sha/ask-voice"
if [ "$(readlink current 2>/dev/null || true)" = "$target" ]; then
  echo "unchanged: current"
else
  ln -sfn "$target" current
  echo "ok: current -> $target"
fi

# 6. TLS
if [ -e tls/cert.pem ] && [ -e tls/key.pem ]; then
  echo "unchanged: tls"
else
  (
    umask 077
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 -subj /CN=ask-voice \
      -addext "subjectAltName=IP:$bind_ip,IP:127.0.0.1" -keyout tls/key.pem -out tls/cert.pem
  )
  chmod 600 tls/key.pem
  chmod 644 tls/cert.pem
  echo "ok: tls certificate generated"
fi

# 7. unit
rendered="$rel/ask-voice.service"
sed -e "s|@GPU@|$gpu|g" -e "s|@BIND@|$bind|g" -e "s|@REVISION@|$revision|g" \
  "$rel/ask-voice/deploy/ask-voice.service.template" > "$rendered"
if cmp -s "$rendered" "$UNIT_DIR/ask-voice.service"; then
  echo "unchanged: unit"
else
  if [ -f "$UNIT_DIR/ask-voice.service" ]; then
    diff -u "$UNIT_DIR/ask-voice.service" "$rendered" || true
  else
    diff -u /dev/null "$rendered" || true
  fi
  printf 'Type yes to continue: '
  read -r answer
  if [ "$answer" != "yes" ]; then
    echo "unit not installed; current now points to releases/$sha - rerun to finish, or ln -sfn back"
    exit 1
  fi
  [ -d "$UNIT_DIR" ] || sudo install -d "$UNIT_DIR"
  sudo install -m 644 "$rendered" "$UNIT_DIR/ask-voice.service" && sudo systemctl daemon-reload
  echo "ok: unit installed"
fi

cat <<NEXT

Next steps (you run these):
  1. Install the voice reference as voices/reuben/ref.wav and ref.txt (mode 600) and write SHA256SUMS.
  2. Create secrets/voice.key (umask 077, mode 600).
  3. sudo systemctl enable --now ask-voice, then journalctl -u ask-voice -n 20 until the model has loaded.
  4. bash $ROOT/current/deploy/smoke.sh --bind $bind
  5. Check GPU isolation with nvidia-smi (service only on GPU $gpu).
NEXT
