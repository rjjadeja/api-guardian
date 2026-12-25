#!/usr/bin/env bash
# Deploys one commit to a Render service and waits until it is live.
# Usage: RENDER_API_KEY=... scripts/deploy.sh <service id> <commit>
set -euo pipefail

service=${1:?service id is missing}
commit=${2:?commit is missing}
: "${RENDER_API_KEY:?RENDER_API_KEY is missing}"
base="https://api.render.com/v1/services/$service/deploys"

render() {
  # The key goes through standard input, so that it never shows up in a process list.
  printf 'header = "Authorization: Bearer %s"\n' "$RENDER_API_KEY" |
    curl -fsS --retry 3 --config - -H 'Content-Type: application/json' "$@"
}

deploy=$(render -X POST "$base" -d "{\"commitId\":\"$commit\"}" | jq -r .id)
echo "Deploy $deploy started"

for _ in $(seq 1 80); do
  status=$(render "$base/$deploy" | jq -r .status)
  case $status in
    live)
      echo "Live"
      exit 0
      ;;
    *failed | canceled | deactivated)
      echo "Deploy ended as $status" >&2
      exit 1
      ;;
  esac
  sleep 10
done
echo "Deploy did not finish in time" >&2
exit 1
