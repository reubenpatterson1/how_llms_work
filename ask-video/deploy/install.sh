#!/usr/bin/env bash
# Run by a human on the video host. Never enables, starts, stops or restarts the service.
set -euo pipefail

ROOT=${ASK_VIDEO_ROOT:-/mnt/video}
UNIT_DIR=${ASK_VIDEO_UNIT_DIR:-/etc/systemd/system}

usage() {
  echo "usage: install.sh --sha <sha> --archive <tar> --bind <ipv4>:8460 --pcm-url https://<ipv4>:8443/video-pcm --slots <1-3> --conda <path> --src-env <path> [--force-busy-gpu]" >&2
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

if [ "$(id -un)" != "ubuntu" ]; then
  echo "install.sh: the unit template hard-codes User=ubuntu and /mnt/video; run as ubuntu" >&2
  exit 2
fi

sha="" archive="" bind="" pcm_url="" slots="" conda="" src_env="" force_busy=0
while [ $# -gt 0 ]; do
  if [ "$1" = "--force-busy-gpu" ]; then force_busy=1; shift; continue; fi
  [ $# -ge 2 ] || usage
  case "$1" in
    --sha) sha=$2 ;;
    --archive) archive=$2 ;;
    --bind) bind=$2 ;;
    --pcm-url) pcm_url=$2 ;;
    --slots) slots=$2 ;;
    --conda) conda=$2 ;;
    --src-env) src_env=$2 ;;
    *) usage ;;
  esac
  shift 2
done

[[ "$sha" =~ ^[0-9a-f]{7,40}$ ]] || { echo "install.sh: invalid --sha" >&2; exit 2; }
[[ "$slots" =~ ^[1-3]$ ]] || { echo "install.sh: invalid --slots" >&2; exit 2; }
oct='(0|[1-9][0-9]{0,2})'
[[ "$bind" =~ ^[1-9][0-9]{0,2}(\.$oct){3}:8460$ ]] || { echo "install.sh: invalid --bind" >&2; exit 2; }
IFS=. read -r o1 o2 o3 o4 <<< "${bind%:*}"
for o in "$o1" "$o2" "$o3" "$o4"; do
  [ "$o" -le 255 ] || { echo "install.sh: invalid --bind" >&2; exit 2; }
done
[[ "$pcm_url" =~ ^https://[1-9][0-9]{0,2}(\.$oct){3}:8443/video-pcm$ ]] || { echo "install.sh: invalid --pcm-url" >&2; exit 2; }
pcm_host=${pcm_url#https://}; pcm_host=${pcm_host%%:*}
IFS=. read -r o1 o2 o3 o4 <<< "$pcm_host"
for o in "$o1" "$o2" "$o3" "$o4"; do
  [ "$o" -le 255 ] || { echo "install.sh: invalid --pcm-url" >&2; exit 2; }
done
[ -n "$conda" ] && [ -x "$conda" ] || { echo "install.sh: --conda is not an executable" >&2; exit 2; }
[ -n "$src_env" ] || { echo "install.sh: --src-env is required" >&2; exit 2; }
[ -n "$archive" ] && [ -f "$archive" ] || { echo "install.sh: archive not found" >&2; exit 2; }
archive="$(cd "$(dirname "$archive")" && pwd)/$(basename "$archive")"
[ "$(basename "$archive")" = "ask-video-$sha.tar" ] || { echo "install.sh: archive name must be ask-video-$sha.tar" >&2; exit 2; }
want="" _rest=""
read -r want _rest < "$archive.sha256" || true
actual=$(sha256sum "$archive" | cut -d' ' -f1)
[ -n "$want" ] && [ "$want" = "$actual" ] || { echo "install.sh: archive checksum failed" >&2; exit 2; }

bind_ip=${bind%:*}
rel="$ROOT/releases/$sha"

if { [ -e "$ROOT/tls/cert.pem" ] && [ ! -e "$ROOT/tls/key.pem" ]; } || { [ ! -e "$ROOT/tls/cert.pem" ] && [ -e "$ROOT/tls/key.pem" ]; }; then
  echo "install.sh: only one of tls/cert.pem and tls/key.pem exists; resolve by hand, nothing changed" >&2
  exit 2
fi

gpu_state=$(nvidia-smi --query-gpu=index,name,memory.used,memory.total --format=csv,noheader) || { echo "install.sh: cannot query the GPU with nvidia-smi" >&2; exit 2; }
nl=$'\n'
if [[ "$gpu_state" == *"$nl"* ]] || ! [[ "$gpu_state" =~ ^[0-9]+,\ [^,]+,\ ([0-9]{1,6})\ MiB,\ [0-9]+\ MiB$ ]]; then
  echo "install.sh: expected exactly one GPU from nvidia-smi" >&2
  exit 2
fi
gpu_used=${BASH_REMATCH[1]}
if [ "$gpu_used" -gt 2048 ] && [ "$force_busy" != 1 ]; then
  echo "install.sh: the GPU is in use ($gpu_state); pass --force-busy-gpu only if you are sure it is yours" >&2
  exit 2
fi

echo "Plan:"
echo "  root:      $ROOT"
echo "  release:   $sha (from $archive)"
echo "  gpu state: $gpu_state"
echo "  gpu processes (pid, used memory):"
nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader 2>&1 | sed 's/^/    /' || true
echo "  bind:      $bind"
echo "  pcm url:   $pcm_url"
echo "  slots:     $slots"
echo "  conda:     $conda (source env: $src_env)"
echo "  unit file: $UNIT_DIR/ask-video.service (second confirmation before it is installed)"
echo "  This script never enables, starts, stops or restarts the service."
printf 'Type yes to continue: '
read -r answer
if [ "$answer" != "yes" ]; then
  echo "aborted; nothing changed"
  exit 1
fi

# 1. layout
changed=0
for d in identities identities/reuben secrets tls; do
  if [ ! -d "$ROOT/$d" ]; then install -d -m 700 "$ROOT/$d"; changed=1; fi
done
for d in releases envs; do
  if [ ! -d "$ROOT/$d" ]; then install -d -m 755 "$ROOT/$d"; changed=1; fi
done
if [ "$changed" = 1 ]; then echo "ok: directories"; else echo "unchanged: directories"; fi

# 2. extract
if [ -d "$rel" ]; then
  echo "unchanged: release $sha"
else
  tmp=$(mktemp -d "$ROOT/releases/.extract.XXXXXX")
  trap 'rm -rf "$tmp"' EXIT
  tar -xf "$archive" -C "$tmp"
  [ -f "$tmp/ask-video/video_service/app.py" ] || { echo "install.sh: archive lacks ask-video/video_service/app.py" >&2; exit 2; }
  mv "$tmp" "$rel"
  trap - EXIT
  echo "ok: release $sha"
fi
[ -f "$rel/ask-video/video_service/app.py" ] || { echo "install.sh: release lacks ask-video/video_service/app.py" >&2; exit 2; }

# 3. placeholder lock
lock="$rel/ask-video/requirements.lock.txt"
svc="$rel/ask-video/requirements-svc.txt"
if head -n 1 "$lock" | grep -q '^# PLACEHOLDER'; then
  echo "install.sh: requirements.lock.txt is still a placeholder; commit the real lock first" >&2
  exit 3
fi

# 4. environment (cloned once from the B0 FlashHead environment)
cd "$ROOT"
env_dir="$ROOT/envs/ask-video"
if [ ! -x "$env_dir/bin/python" ]; then
  "$conda" create -y -p "$env_dir" --clone "$src_env"
  echo "ok: environment"
else
  echo "unchanged: environment"
fi
sums=$(sha256sum "$svc" "$lock" | cut -d' ' -f1)
if [ "$(cat "$env_dir/.installed" 2>/dev/null || true)" = "$sums" ]; then
  echo "unchanged: packages"
else
  "$env_dir/bin/pip" install -r "$svc"
  printf '%s\n' "$sums" > "$env_dir/.installed"
  echo "ok: packages"
fi
freeze=$("$env_dir/bin/pip" freeze)
for pin in torch==2.7.1 flash_attn==2.8.0.post2 numpy==1.26.4 mediapipe==0.10.15 opencv-python==4.11.0.86 xfuser==0.4.5; do
  if [[ "$nl$freeze$nl" != *"$nl$pin$nl"* && "$nl$freeze" != *"$nl$pin+"* ]]; then
    echo "install.sh: missing pin $pin" >&2
    exit 3
  fi
done
echo "unchanged: pins verified"

# 5. current symlink
target="releases/$sha/ask-video"
if [ -e current ] && [ ! -L current ]; then
  echo "install.sh: $ROOT/current exists and is not a symlink; resolve by hand, nothing changed" >&2
  exit 2
fi
if [ "$(readlink current 2>/dev/null || true)" = "$target" ]; then
  echo "unchanged: current"
else
  ln -sfn "$target" current
  echo "ok: current -> $target"
fi

# 6. TLS
if [ -e tls/cert.pem ] && [ -e tls/key.pem ]; then
  echo "unchanged: tls"
  san=$(openssl x509 -noout -ext subjectAltName -in tls/cert.pem 2>/dev/null) || san=""
  if [ -n "$san" ] && ! printf '%s\n' "$san" | grep -Eq "IP Address:$bind_ip(,|\$)"; then
    echo "warning: existing certificate does not list $bind_ip (delete the pair by hand to regenerate)"
  fi
else
  (
    umask 077
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 -subj /CN=ask-video \
      -addext "subjectAltName=IP:$bind_ip" -keyout tls/key.pem -out tls/cert.pem
  )
  chmod 600 tls/key.pem
  chmod 644 tls/cert.pem
  echo "ok: tls certificate generated"
fi

# 7. unit
rendered="$rel/ask-video.service"
sed -e "s|@SLOTS@|$slots|g" -e "s|@BIND@|$bind|g" -e "s|@PCM_URL@|$pcm_url|g" \
  "$rel/ask-video/deploy/ask-video.service.template" > "$rendered"
if cmp -s "$rendered" "$UNIT_DIR/ask-video.service"; then
  echo "unchanged: unit"
else
  if [ -f "$UNIT_DIR/ask-video.service" ]; then
    diff -u "$UNIT_DIR/ask-video.service" "$rendered" || true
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
  sudo install -m 644 "$rendered" "$UNIT_DIR/ask-video.service" || { echo "install.sh: unit install failed" >&2; exit 1; }
  sudo systemctl daemon-reload || { echo "install.sh: daemon-reload failed" >&2; exit 1; }
  echo "ok: unit installed"
fi

cat <<NEXT

Next steps (you run these):
  O3. Create secrets/video.key: (umask 077; openssl rand -hex 32 > $ROOT/secrets/video.key); copy the same file to the ask host (mode 600).
  O4. Copy still_512.png to identities/reuben/source.png (chmod 600) and write identities/reuben/SHA256SUMS.
  O5. Make the idle loop with tools/make_idle.py while the GPU is still free.
  O6. Put the ask certificate fingerprint into secrets/ask-cert.sha256 (mode 600).
  O7. sudo systemctl enable --now ask-video, then journalctl -u ask-video -f until "ready slots=$slots".
  O8. bash $ROOT/current/deploy/smoke.sh --bind $bind
NEXT
