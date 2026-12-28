#!/bin/sh
# Starts the whole demo: Conduit, AgentPay, the web app and the chat server.
#   demo/start.sh          start it, and stop it again with Ctrl-C (the data is kept)
#   demo/start.sh reset    delete the demo's data and keys, for a clean start
# Meant for Docker Desktop. It has its own containers and volumes, apart from `make up`.
set -eu
cd "$(dirname "$0")/.."
CONDUIT_DIR="${CONDUIT_DIR:-../conduit}"

if [ ! -f "$CONDUIT_DIR/docker-compose.yml" ]; then
  echo "Conduit is not at $CONDUIT_DIR. Set CONDUIT_DIR to its folder." >&2
  exit 1
fi

conduit() {
  docker compose -p agentpay-demo-conduit --project-directory "$CONDUIT_DIR" \
    -f "$CONDUIT_DIR/docker-compose.yml" -f demo/conduit.yml "$@"
}
# --env-file: nothing in your own .env reaches the demo's containers.
agentpay() {
  docker compose -p agentpay-demo --env-file .env.demo --profile observe \
    -f docker-compose.yml -f demo/agentpay.yml "$@"
}

# Made once and kept: the databases were written with them. Written whole or not at all.
if [ ! -f .env.demo ]; then
  old_umask=$(umask)
  umask 077 # the keys are for you only; set before the file is created
  : > .env.demo.new
  for name in SHOP_AGENT_KEY SHOP_GUARD_KEY GUARD_AGENT_KEY GUARD_CONDUIT_KEY GUARD_TICKET_KEY; do
    key=$(openssl rand -hex 32)
    echo "$name=$key" >> .env.demo.new
  done
  key=$(openssl rand -base64 32)
  echo "GUARD_AUDIT_KEY=$key" >> .env.demo.new
  mv .env.demo.new .env.demo
  umask "$old_umask"
fi
set -a
. ./.env.demo
set +a
export API_KEYS="agentpay:write:$GUARD_CONDUIT_KEY"
export WEB_AGENT_URL=http://host.docker.internal:8300
# Traces from the containers and from the chat server, which runs here.
export OTEL_ENDPOINT=http://jaeger:4318 PROMETHEUS_CONFIG=prometheus-demo.yml
# The demo pays through its own Conduit, whatever your shell or .env says.
export GUARD_CONDUIT_URL=http://host.docker.internal:8000 GUARD_CONDUIT_PROVIDER=
export AGENT_SHOP_URL=http://localhost:8100 AGENT_GUARD_URL=http://localhost:8201

if [ "${1:-}" = "reset" ]; then
  agentpay down -v
  conduit down -v
  rm .env.demo
  echo "The demo's data and keys are gone."
  exit 0
fi

for port in 3000 3001 4318 8000 8100 8200 8201 8300 9090 16686; do
  if lsof -nP -iTCP:$port -sTCP:LISTEN >/dev/null 2>&1; then
    echo "Port $port is in use. Stop what uses it (make down, Conduit, or another demo) first." >&2
    exit 1
  fi
done

# A second Ctrl-C must not cut the stopping short.
stop() {
  trap '' INT TERM
  echo
  echo "Stopping the demo"
  agentpay stop || true
  conduit stop || true
}
trap stop EXIT
trap 'exit 0' INT TERM
conduit up -d --build --wait api
agentpay up -d --build --wait

echo
echo "Open http://localhost:3000. Press Ctrl-C here to stop."
echo "Dashboard: http://localhost:3001   Traces: http://localhost:16686"
echo
# The chat server is given none of the keys that pay, sign the audit log or fix prices.
env -u GUARD_CONDUIT_KEY -u GUARD_AUDIT_KEY -u SHOP_GUARD_KEY -u API_KEYS \
  OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 \
  uv run uvicorn --factory agentpay.agent.web:create_app --port 8300
