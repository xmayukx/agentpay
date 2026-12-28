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


def verify(public_key: str, signature: str, message: bytes) -> bool:
    key, proof = decode(public_key, 32), decode(signature, 64)
    if key is None or proof is None:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(proof, message)
    except (InvalidSignature, ValueError):
        return False
    return True


def enrolment_message(user_id: str, public_key: str) -> bytes:
    """What a new key signs to show that whoever enrols it holds its private half."""
    return f"agentpay:enrol-key:v1:{user_id}:{public_key}".encode()
