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
agentpay() { docker compose -p agentpay-demo "$@"; }

# Made once and kept: the databases were written with them.
if [ ! -f .env.demo ]; then
  old_umask=$(umask)
  umask 077 # the keys are for you only; set before the file is created
  {
    for name in SHOP_AGENT_KEY SHOP_GUARD_KEY GUARD_AGENT_KEY GUARD_CONDUIT_KEY GUARD_TICKET_KEY; do
      echo "$name=$(openssl rand -hex 32)"
    done
    echo "GUARD_AUDIT_KEY=$(openssl rand -base64 32)"
  } > .env.demo
  umask "$old_umask"
fi
set -a
. ./.env.demo
set +a
export API_KEYS="agentpay:write:$GUARD_CONDUIT_KEY"
export WEB_AGENT_URL=http://host.docker.internal:8300

if [ "${1:-}" = "reset" ]; then
  agentpay down -v
  conduit down -v
  rm .env.demo
  echo "The demo's data and keys are gone."
  exit 0
fi

if curl -s -o /dev/null --max-time 2 http://localhost:8300/; then
  echo "Something already uses port 8300. Stop it first." >&2
  exit 1
fi

trap 'echo; echo "Stopping the demo"; agentpay stop; conduit stop' EXIT
trap 'exit 0' INT TERM
conduit up -d --build --wait api
agentpay up -d --build --wait

echo
echo "Open http://localhost:3000. Press Ctrl-C here to stop."
echo
uv run uvicorn --factory agentpay.agent.web:create_app --port 8300
