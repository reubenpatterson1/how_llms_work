#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

sha="${1:-}"
if ! [[ "$sha" =~ ^[0-9a-f]{7,40}$ ]]; then
  echo "usage: pack.sh <sha> (7-40 lowercase hex characters)" >&2
  exit 2
fi
git cat-file -e "${sha}^{commit}"

work="${ASK_VOICE_WORK:-.claude/ask-voice-work}"
mkdir -p "$work"
name="ask-voice-${sha}.tar"
git archive --format=tar -o "$work/$name" "$sha" ask-voice \
  ask-instructor/ask_service/__init__.py ask-instructor/ask_service/textnorm.py ask-instructor/ask_service/spoken.py
(cd "$work" && shasum -a 256 "$name" > "$name.sha256")
echo "$work/$name"
