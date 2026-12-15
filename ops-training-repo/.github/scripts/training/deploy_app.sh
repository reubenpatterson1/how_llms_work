#!/usr/bin/env bash
# Deploys one learner app to the training namespace. Never prints the key.
set -euo pipefail
key="${OPENWEATHER_API_KEY-}"; unset OPENWEATHER_API_KEY

KUBECTL="${KUBECTL:-kubectl}"
OPERATOR_TIMEOUT_S="${OPERATOR_TIMEOUT_S:-120}"
ROLLOUT_TIMEOUT_S="${ROLLOUT_TIMEOUT_S:-300}"
READY_TIMEOUT_S="${READY_TIMEOUT_S:-120}"
POLL_S="${POLL_S:-5}"
CTX=vat-dev
NS=training
TOOL="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/training_apps.py"

if ! [[ "${APP-}" =~ ^app-[0-9a-f]{6}$ ]] || [[ "$APP" != "$(basename "${APP_DIR-}")" ]]; then
  echo "ERROR: APP must be app-xxxxxx and match the folder name of APP_DIR" >&2
  exit 1
fi

k() { "$KUBECTL" --context "$CTX" -n "$NS" "$@"; }

selector=""

diagnostics() {
  k get "application/$APP" "deployment/$APP" -o wide || true
  selector="$(k get deployment "$APP" -o json 2>/dev/null | python3 -c '
import json, sys
m = json.load(sys.stdin)["spec"]["selector"]["matchLabels"]
print(",".join(f"{k}={m[k]}" for k in sorted(m)))
' 2>/dev/null)" || selector=""
  if [[ -z "$selector" ]]; then
    echo "no pods selected: deployment/$APP not found"
    return 0
  fi
  k get pods -l "$selector" -o json | python3 -c '
import json, sys
for p in json.load(sys.stdin)["items"]:
    st = p.get("status", {})
    w = [c["state"]["waiting"].get("reason", "-") for c in st.get("containerStatuses", [])
         if "waiting" in c.get("state", {})]
    print("pod %s phase=%s waiting=%s" % (p["metadata"]["name"], st.get("phase", "-"), ",".join(w) or "-"))
' || true
}

fail() {
  echo "ERROR: $APP: $1" >&2
  diagnostics
  exit 1
}

NEEDS_SECRET="$(python3 "$TOOL" field "$APP_DIR" needs_secret)"
OWNER="$(python3 "$TOOL" field "$APP_DIR" owner)"
DIGEST="${IMAGE##*@}"

start=$SECONDS
mark=$SECONDS
t_secret=0

if [[ "$NEEDS_SECRET" == "yes" ]]; then
  key="${key//$'\r'/}"
  key="${key#"${key%%[![:space:]]*}"}"
  key="${key%"${key##*[![:space:]]}"}"
  if [[ -z "$key" ]]; then
    echo "ERROR: OPENWEATHER_API_KEY is not set for environment training-dev; ask an admin" >&2
    exit 1
  fi
  printf '%s' "$key" \
    | k create secret generic "$APP-openweather" --from-file=OPENWEATHER_API_KEY=/dev/stdin --dry-run=client -o yaml \
    | k apply --server-side --force-conflicts --field-manager=ops-training-deploy -f -
  t_secret=$((SECONDS - mark))
fi
key=""; unset key

mark=$SECONDS
python3 "$TOOL" manifest "$APP_DIR" --image "$IMAGE" | k apply -f -
t_apply=$((SECONDS - mark))

mark=$SECONDS
deadline=$((SECONDS + OPERATOR_TIMEOUT_S))
while true; do
  images="$(k get deployment "$APP" -o jsonpath='{.spec.template.spec.containers[*].image}' 2>/dev/null)" || images=""
  updated=no
  for img in $images; do
    if [[ "$img" == *"@$DIGEST" ]]; then updated=yes; fi
  done
  [[ "$updated" == "yes" ]] && break
  if (( SECONDS >= deadline )); then
    fail "the operator did not update deployment/$APP to the new image within ${OPERATOR_TIMEOUT_S}s"
  fi
  sleep "$POLL_S"
done
t_operator=$((SECONDS - mark))

mark=$SECONDS
if ! k rollout status "deployment/$APP" --timeout="${ROLLOUT_TIMEOUT_S}s"; then
  fail "rollout did not complete"
fi
t_rollout=$((SECONDS - mark))

mark=$SECONDS
deadline=$((SECONDS + READY_TIMEOUT_S))
while true; do
  selector="$(k get deployment "$APP" -o json 2>/dev/null | python3 -c '
import json, sys
m = json.load(sys.stdin)["spec"]["selector"]["matchLabels"]
print(",".join(f"{k}={m[k]}" for k in sorted(m)))
' 2>/dev/null)" || selector=""
  if [[ -n "$selector" ]] && k get pods -l "$selector" -o json 2>/dev/null | python3 -c '
import json, sys
digest = sys.argv[1]
for p in json.load(sys.stdin)["items"]:
    st = p.get("status", {})
    ready = any(c.get("type") == "Ready" and c.get("status") == "True" for c in st.get("conditions", []))
    new = any(c.get("imageID", "").endswith("@" + digest) for c in st.get("containerStatuses", []))
    if ready and new:
        sys.exit(0)
sys.exit(1)
' "$DIGEST" 2>/dev/null; then
    break
  fi
  if (( SECONDS >= deadline )); then
    fail "no ready pod runs the new image within ${READY_TIMEOUT_S}s"
  fi
  sleep "$POLL_S"
done
t_ready=$((SECONDS - mark))
t_total=$((SECONDS - start))

{
  echo "## Deployed $APP"
  echo "- Owner: $OWNER"
  echo "- Image: $IMAGE"
  echo "- URL: https://$APP-training.tools.fubotv.net/"
  echo "- Seconds: secret $t_secret, apply $t_apply, operator $t_operator, rollout $t_rollout, ready $t_ready, total $t_total"
  echo
  echo "The app is running. DNS for a new address can take a few minutes to appear. If the link does not open yet, wait 2 to 3 minutes and try again; opening it too early can make your computer remember the failure."
} >> "${GITHUB_STEP_SUMMARY:-/dev/stdout}"
