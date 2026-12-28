#!/bin/sh
# docker compose, for the Conduit the live tests run.
dir="${CONDUIT_DIR:-../conduit}"
exec docker compose -p "${CONDUIT_PROJECT:-agentpay-live-conduit}" --project-directory "$dir" --env-file /dev/null \
  -f "$dir/docker-compose.yml" -f tests/live/conduit.yml "$@"
