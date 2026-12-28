#!/bin/sh
# Starts a throwaway stack with a real Conduit (mock provider, no money), runs the failure
# tests against it, and removes it. Needs Docker, uv, and Conduit (CONDUIT_DIR).
set -eu
cd "$(dirname "$0")/../.."

for port in 8000 8100 8200 8201 5435 5436; do
  if nc -z 127.0.0.1 $port >/dev/null 2>&1; then  # also sees ports Docker holds
    echo "Port $port is in use. Stop the demo or other stacks first." >&2
    exit 1
  fi
done

for name in SHOP_AGENT_KEY SHOP_GUARD_KEY GUARD_AGENT_KEY GUARD_CONDUIT_KEY GUARD_TICKET_KEY; do
  key=$(openssl rand -hex 32)
  export "$name=$key"
done
GUARD_AUDIT_KEY=$(openssl rand -base64 32)
export GUARD_AUDIT_KEY API_KEYS="agentpay:write:$GUARD_CONDUIT_KEY"
export GUARD_CONDUIT_URL=http://conduit:8000 GUARD_CONDUIT_PROVIDER=mock
export OTEL_ENDPOINT= LIVE=1
# Never whatever the shell has: the cleanup removes these projects' data.
export STACK=agentpay-live CONDUIT_PROJECT=agentpay-live-conduit

agentpay() {
  docker compose -p agentpay-live --env-file /dev/null \
    -f docker-compose.yml -f tests/live/agentpay.yml "$@"
}
remove() {
  status=$?
  if [ "$status" -ne 0 ]; then
    agentpay logs --tail 60 guard-agent guard-worker guard || true
    sh tests/live/conduit.sh logs --tail 60 api || true
  fi
  agentpay down -v >/dev/null 2>&1 || true
  sh tests/live/conduit.sh down -v >/dev/null 2>&1 || true
  docker network rm agentpay-live-pay >/dev/null 2>&1 || true
}
trap remove EXIT
trap 'exit 130' INT TERM  # so that Ctrl-C removes the stack in every shell

docker network create agentpay-live-pay >/dev/null
sh tests/live/conduit.sh up -d --build --wait api
agentpay up -d --build --wait shop guard guard-agent guard-worker
# If the Guard cannot reach Conduit, say so now, not after every test has timed out.
agentpay exec -T guard-worker python -c \
  'import urllib.request; urllib.request.urlopen("http://conduit:8000/healthz", timeout=10)'
uv run --frozen pytest tests/live -v "$@"
