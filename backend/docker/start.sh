#!/usr/bin/env bash
# Runs the API and the worker with its scheduler in one container, for hosts that offer only one.
# When one of them ends, the container ends too and the host starts it again.
set -euo pipefail

alembic upgrade head

run_worker() {
  # The API answers during the first setup of the demo; its data appears when this is done.
  if [ "${DEMO_MODE:-false}" = "true" ]; then
    python -m app.demo.seed
  fi
  exec celery -A app.jobs.tasks worker --pool solo --beat --queues ingest,default \
    --without-gossip --without-mingle --without-heartbeat
}

uvicorn app.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8083}" --no-access-log \
  --timeout-graceful-shutdown 10 &
api=$!
run_worker &
worker=$!

stopping=0
stop() {
  stopping=1
  kill -TERM "$api" "$worker" 2>/dev/null || true
}
trap stop TERM INT

wait -n "$api" "$worker" || true
if [ "$stopping" = 1 ]; then
  wait || true
  exit 0
fi
echo "A process ended unexpectedly, stopping the container." >&2
stop
wait || true
exit 1
