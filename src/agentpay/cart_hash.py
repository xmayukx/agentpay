"""The fingerprint of an order. The Shop makes it and the Guard checks it for itself."""

import hashlib
import json


def content_hash(cart_id: str, lines: list[dict], total: int, currency: str) -> str:
    """One fingerprint of exactly what is being bought. Approvals will sign it."""
    content = {"cart_id": cart_id, "currency": currency, "lines": lines, "total_cents": total}
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
