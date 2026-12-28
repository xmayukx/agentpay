#!/bin/sh
# Puts a throwaway stack under load with scripted agents (no model, no money) and measures it.
# The stack, its data, Grafana and Jaeger stay up afterwards; `./bench/run.sh down` removes them.
set -eu
cd "$(dirname "$0")/.."

agentpay() {
  docker compose -p agentpay-bench --env-file /dev/null --profile observe \
    -f docker-compose.yml -f bench/compose.yml "$@"
}
conduit() {
  dir="${CONDUIT_DIR:-../conduit}"
  docker compose -p agentpay-bench-conduit --project-directory "$dir" --env-file /dev/null \
    -f "$dir/docker-compose.yml" -f tests/live/conduit.yml -f bench/conduit.yml "$@"
}
# Keys made for this run only. Compose wants them to be set even to take the stack down.
for name in SHOP_AGENT_KEY SHOP_GUARD_KEY GUARD_AGENT_KEY GUARD_CONDUIT_KEY GUARD_TICKET_KEY; do
  key=$(openssl rand -hex 32)
  export "$name=$key"
done
GUARD_AUDIT_KEY=$(openssl rand -base64 32)
export GUARD_AUDIT_KEY API_KEYS="agentpay:write:$GUARD_CONDUIT_KEY"
export GUARD_CONDUIT_URL=http://conduit:8000 GUARD_CONDUIT_PROVIDER=mock
export OTEL_ENDPOINT=http://jaeger:4318 PROMETHEUS_CONFIG=../bench/prometheus.yml
export STACK=agentpay-bench CONDUIT_PROJECT=agentpay-bench-conduit  # for tests/live/stack.py

remove() {
  agentpay down -v >/dev/null 2>&1 || true
  conduit down -v >/dev/null 2>&1 || true
  docker network rm agentpay-live-pay >/dev/null 2>&1 || true
}
if [ "${1:-}" = down ]; then
  remove
  exit 0
fi

for port in 3001 4318 8000 8100 8200 8201 9090 16686 5435 5436; do
  if nc -z 127.0.0.1 $port >/dev/null 2>&1; then
    echo "Port $port is in use. Stop the demo (or run ./bench/run.sh down) first." >&2
    exit 1
  fi
done

remove  # what an earlier run may have left: its data was made with other keys
docker network create agentpay-live-pay >/dev/null
conduit up -d --build --wait api
agentpay up -d --build --wait shop guard guard-agent guard-worker jaeger prometheus grafana
uv run --frozen python bench/load.py "$@"
echo "Grafana http://localhost:3001  Jaeger http://localhost:16686  (./bench/run.sh down when done)"
