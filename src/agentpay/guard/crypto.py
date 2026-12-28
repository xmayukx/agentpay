"""Ed25519, as the browser's WebCrypto produces it: raw 32 byte keys and 64 byte signatures,
both sent as base64."""

import base64
import binascii

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def decode(value: str, length: int) -> bytes | None:
    """Strict base64 of exactly `length` bytes, else None."""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return None
    # One byte string, one spelling: otherwise a key could be enrolled twice.
    if len(raw) != length or base64.b64encode(raw).decode() != value:
        return None
    return raw


P = 2**255 - 19
D = -121665 * pow(121666, -1, P) % P


def is_weak_key(key: bytes) -> bool:
    """True for bytes that are not a proper point, or a point of small order. For those one
    fixed signature verifies any message, so holding it proves nothing."""
    y = int.from_bytes(key, "little") & ((1 << 255) - 1)
    if y >= P:
        return True
    xx = (y * y - 1) * pow(D * y * y + 1, -1, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    if (x * x - xx) % P:
        return True  # not on the curve
    for _ in range(3):  # times 8, the curve's cofactor
        t = D * x * x * y * y % P
        x, y = (2 * x * y * pow(1 + t, -1, P) % P, (y * y + x * x) * pow(1 - t, -1, P) % P)
    return (x, y) == (0, 1)


def verify(public_key: str, signature: str, message: bytes) -> bool:
    key, proof = decode(public_key, 32), decode(signature, 64)
    if key is None or proof is None or is_weak_key(key):
        return False
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(proof, message)
    except (InvalidSignature, ValueError):
        return False
    return True


def enrolment_message(user_id: str, public_key: str) -> bytes:
    """What a new key signs to show that whoever enrols it holds its private half."""
    return f"agentpay:enrol-key:v1:{user_id}:{public_key}".encode()
