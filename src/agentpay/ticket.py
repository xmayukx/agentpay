"""A short-lived pass to chat: who you are, and which of your mandates to shop against.

The Guard makes it for a signed-in user. The chat server checks it, and so never needs the
user's password or session.
"""

import base64
import hashlib
import hmac
import json
import time

LIFETIME = 600  # seconds


def _mac(key: str, body: str) -> str:
    message = f"agentpay:chat-ticket:v1:{body}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def make(key: str, user_id: str, mandate_id: str, now: float | None = None) -> str:
    expires = int((time.time() if now is None else now) + LIFETIME)
    claims = json.dumps([user_id, mandate_id, expires])
    body = base64.urlsafe_b64encode(claims.encode()).decode()
    return f"{body}.{_mac(key, body)}"


def read(key: str, ticket: str) -> tuple[str, str] | None:
    """The user and mandate, or None if the ticket is forged or out of date."""
    body, _, mac = ticket.partition(".")
    if not ticket.isascii() or not hmac.compare_digest(mac, _mac(key, body)):
        return None
    user_id, mandate_id, expires = json.loads(base64.urlsafe_b64decode(body))
    return (user_id, mandate_id) if time.time() < expires else None
