"""The running system, as the tests reach it: real containers, a real Conduit (its mock
provider) and the real databases. tests/live/run.sh starts it."""

import base64
import json
import os
import subprocess
import time
import uuid

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

SHOP = "http://localhost:8100"
USER_API = "http://localhost:8200"
CHECKOUT = "http://localhost:8201"
AGENTPAY = ["docker", "compose", "-p", os.environ.get("STACK", "agentpay-live")]


def bearer(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


def run(*command: str, check: bool = True) -> subprocess.CompletedProcess:
    done = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if check and done.returncode:
        raise RuntimeError(f"{' '.join(command)}\n{done.stdout}{done.stderr}")
    return done


def agentpay(*args: str, check: bool = True):
    return run(*AGENTPAY, *args, check=check)


def conduit(*args: str):
    return run("sh", "tests/live/conduit.sh", *args)


def sql(service: str, database: str, query: str) -> str:
    """As the database's owner: what someone who got into it could do."""
    args = ("exec", "-T", service, "psql", "-v", "ON_ERROR_STOP=1", "-tA", "-d", database)
    if service == "conduit-db":
        return conduit("exec", "-T", "db", *args[3:], "-U", "conduit", "-c", query).stdout.strip()
    return agentpay(*args, "-U", "agentpay", "-c", query).stdout.strip()


def payments(cart_id: str) -> list[tuple[int, str]]:
    """What Conduit holds for a cart: (amount, status) of each payment ever made for it."""
    mine = f"select order_id from checkouts where cart_id = '{cart_id}'"
    order_id = sql("guard-db", "guard", mine)
    assert order_id, "the Guard never saw this cart"
    query = f"select amount, status from payments where description = 'AgentPay order {order_id}'"
    rows = sql("conduit-db", "conduit", query).splitlines()
    return [(int(amount), status) for amount, status in (row.split("|") for row in rows)]


def cart(product: str, quantity: int = 1) -> str:
    """Filled with the agent's key, as the agent would."""
    headers = bearer(os.environ["SHOP_AGENT_KEY"])
    with httpx.Client(base_url=SHOP, headers=headers, timeout=20) as shop:
        made = shop.post("/carts")
        made.raise_for_status()
        cart_id = made.json()["id"]
        shop.put(
            f"/carts/{cart_id}/items/{product}", json={"quantity": quantity}
        ).raise_for_status()
    return cart_id


def checkout(mandate_id: str, cart_id: str) -> dict:
    reply = httpx.post(
        f"{CHECKOUT}/checkouts",
        headers=bearer(os.environ["GUARD_AGENT_KEY"]),
        json={"mandate_id": mandate_id, "cart_id": cart_id},
        timeout=120,
    )
    reply.raise_for_status()
    return reply.json()


class User:
    """A person with a signing key, using the Guard's user API as the web app does."""

    def __init__(self):
        self.private = Ed25519PrivateKey.generate()
        email, password = f"live-{uuid.uuid4().hex}@example.com", "a-long-test-password"
        self.api = httpx.Client(base_url=USER_API, timeout=30)
        who = {"email": email, "password": password}
        self.id = self._ok(self.api.post("/users", json=who))["id"]
        token = self._ok(self.api.post("/sessions", json=who))["token"]
        self.api.headers.update(bearer(token))
        public = base64.b64encode(self.private.public_key().public_bytes_raw()).decode()
        key = {
            "password": password,
            "public_key": public,
            "signature": self.sign(f"agentpay:enrol-key:v1:{self.id}:{public}"),
        }
        self.key_id = self._ok(self.api.post("/keys", json=key))["id"]

    @staticmethod
    def _ok(reply: httpx.Response):
        assert reply.is_success, f"{reply.request.url}: {reply.status_code} {reply.text}"
        return reply.json()

    def sign(self, message: str) -> str:
        return base64.b64encode(self.private.sign(message.encode())).decode()

    def limit(self, per_order: int, total: int) -> str:
        terms = {
            "id": f"mnd_{uuid.uuid4().hex}",
            "user_id": self.id,
            "key_id": self.key_id,
            "shops": ["demo-shop"],
            "currency": "USD",
            "per_order_cents": per_order,
            "total_cents": total,
            "expires_at": int(time.time()) + 3600,
        }
        payload = json.dumps(terms)
        body = {"payload": payload, "signature": self.sign(f"agentpay:mandate:v1:{payload}")}
        return self._ok(self.api.post("/mandates", json=body))["id"]

    def order(self, cart_id: str) -> dict:
        found = self._ok(self.api.get("/orders", params={"limit": 100}))
        return next(order for order in found if order["cart_id"] == cart_id)

    def approval(self, order: dict) -> dict:
        """A signed yes to exactly this order."""
        payload = json.dumps(
            {
                "user_id": self.id,
                "key_id": self.key_id,
                "mandate_id": order["mandate_id"],
                "cart_id": order["cart_id"],
                "content_hash": order["content_hash"],
                "total_cents": order["total_cents"],
                "currency": order["currency"],
                "expires_at": int(time.time()) + 300,
            }
        )
        return {"payload": payload, "signature": self.sign(f"agentpay:approval:v1:{payload}")}

    def approve(self, cart_id: str) -> None:
        body = self.approval(self.order(cart_id))
        self._ok(self.api.post(f"/approvals/{cart_id}", json=body))


def wait_for(what: str, check, seconds: int = 180):
    """The worker finishes what was left over; give it time."""
    deadline = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < deadline, f"still waiting for {what}"
        time.sleep(2)
    return found
