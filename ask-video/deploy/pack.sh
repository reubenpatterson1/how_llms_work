#!/usr/bin/env bash
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

sha="${1:-}"
if ! [[ "$sha" =~ ^[0-9a-f]{7,40}$ ]]; then
  echo "usage: pack.sh <sha> (7-40 lowercase hex characters)" >&2
  exit 2
fi
git cat-file -e "${sha}^{commit}"

work=".claude/ask-video-work"
mkdir -p "$work"
name="ask-video-${sha}.tar"
git archive --format=tar -o "$work/$name" "$sha" ask-video
(cd "$work" && shasum -a 256 "$name" > "$name.sha256")
echo "$work/$name"
