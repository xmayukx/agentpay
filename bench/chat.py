"""One real chat turn against the load test's stack, so that the dashboard and the traces have
the model in them too. Costs a little Claude credit. Run after bench/run.sh."""

import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests" / "live"))

from stack import User  # noqa: E402

CHAT = "http://localhost:8300"


def setting(service: str, name: str) -> str:
    """A key as the running container was given it: bench/run.sh makes new ones each time."""
    command = ["docker", "exec", f"agentpay-bench-{service}-1", "printenv", name]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def main() -> None:
    env = dict(
        os.environ,
        SHOP_AGENT_KEY=setting("shop", "SHOP_AGENT_KEY"),
        GUARD_AGENT_KEY=setting("guard-agent", "GUARD_AGENT_KEY"),
        GUARD_TICKET_KEY=setting("guard", "GUARD_TICKET_KEY"),
        AGENT_SHOP_URL="http://localhost:8100",
        AGENT_GUARD_URL="http://localhost:8201",
        OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318",
    )
    command = ["uvicorn", "--factory", "agentpay.agent.web:create_app", "--port", "8300"]
    server = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL)
    try:
        for _ in range(60):
            if server.poll() is not None:
                sys.exit("The chat server stopped. Is port 8300 already in use?")
            try:
                httpx.get(f"{CHAT}/healthz").raise_for_status()
                break
            except httpx.HTTPError:
                time.sleep(1)
        else:
            sys.exit("The chat server did not answer")
        time.sleep(12)  # for Prometheus to see the counters before they move
        if server.poll() is not None:  # something else answered on its port
            sys.exit("The chat server stopped. Is port 8300 already in use?")
        you = User()
        mandate = you.limit(per_order=25_000_000, total=100_000_000)
        ticket = you._ok(you.api.post(f"/mandates/{mandate}/chat-ticket"))["ticket"]
        body = {"ticket": ticket, "message": "Buy one Wasp."}
        with httpx.stream("POST", f"{CHAT}/chat", json=body, timeout=120) as reply:
            reply.raise_for_status()
            for line in reply.iter_lines():
                if line.startswith("data:"):
                    print(line[:120])
        time.sleep(15)  # for the traces to be sent and the counters to be read
    finally:
        server.terminate()
        server.wait()


if __name__ == "__main__":
    main()
