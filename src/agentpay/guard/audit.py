"""The record of every decision, chained so that changing it shows.

Each entry holds the hash of the one before. That alone does not catch a cut-off tail or a
rewrite from the start, so after each entry the Guard signs the latest hash and appends it
to a file outside the database. The signing key is not in the database either.

Call `append` last in a transaction, and `publish` with its result after the commit.
"""

import base64
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import crypto
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import FIRST_HASH, AuditEntry, AuditHead, utcnow

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Checkpoint:
    seq: int
    hash: str


def _digest(body: str) -> str:
    return hashlib.sha256(body.encode()).hexdigest()


async def append(session: AsyncSession, user_id: str, event: str, data: dict) -> Checkpoint:
    """Add an entry to the caller's transaction."""
    # Everything else first: the head is always the last lock taken, so no two can deadlock.
    await session.flush()
    head = await session.get(AuditHead, 1, with_for_update=True, populate_existing=True)
    head.seq += 1
    body = json.dumps(
        {
            "seq": head.seq,
            "at": utcnow().isoformat(),
            "user_id": user_id,
            "event": event,
            "data": data,
            "prev": head.hash,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    head.hash = _digest(body)
    session.add(AuditEntry(seq=head.seq, user_id=user_id, body=body, hash=head.hash))
    return Checkpoint(head.seq, head.hash)


def _private_key(settings: AuditSettings) -> Ed25519PrivateKey:
    seed = base64.b64decode(settings.audit_key.get_secret_value())
    return Ed25519PrivateKey.from_private_bytes(seed)


def _message(seq: int, digest: str) -> bytes:
    return f"agentpay:audit:v1:{seq}:{digest}".encode()


def publish(settings: AuditSettings, checkpoint: Checkpoint) -> None:
    """Keep a signed copy outside the database. The entry is already committed, so a failure
    here is logged rather than raised."""
    signature = _private_key(settings).sign(_message(checkpoint.seq, checkpoint.hash))
    line = json.dumps(
        {
            "seq": checkpoint.seq,
            "hash": checkpoint.hash,
            "signature": base64.b64encode(signature).decode(),
        }
    )
    try:
        with open(settings.audit_file, "a") as file:
            file.write(line + "\n")
    except OSError:
        log.exception("could not write the audit checkpoint for entry %s", checkpoint.seq)


async def entries_of(
    session: AsyncSession, user_id: str, limit: int, offset: int
) -> list[AuditEntry]:
    """Newest first."""
    query = select(AuditEntry).where(AuditEntry.user_id == user_id)
    query = query.order_by(AuditEntry.seq.desc()).limit(limit).offset(offset)
    return list((await session.execute(query)).scalars())


async def verify(session: AsyncSession, settings: AuditSettings) -> list[str]:
    """What is wrong with the log. An empty list means nothing was found."""
    problems, hashes, previous = [], {}, FIRST_HASH
    rows = await session.stream_scalars(select(AuditEntry).order_by(AuditEntry.seq))
    expected = 1
    async for row in rows:
        if row.seq != expected:
            problems.append(f"entry {expected} is missing")
        try:
            body = json.loads(row.body)
            linked = (body["seq"], body["prev"], body["user_id"]) == (
                row.seq,
                previous,
                row.user_id,
            )
        except (ValueError, KeyError, TypeError):
            linked = False
        if not linked or _digest(row.body) != row.hash:
            problems.append(f"entry {row.seq} was altered")
        previous = hashes[row.seq] = row.hash
        expected = row.seq + 1

    public = base64.b64encode(_private_key(settings).public_key().public_bytes_raw()).decode()
    try:
        lines = Path(settings.audit_file).read_text().splitlines()  # noqa: ASYNC240
    except FileNotFoundError:
        lines = []
    if hashes and not lines:
        problems.append("there are no checkpoints to compare with")
    for line in lines:
        try:
            point = json.loads(line)
            seq, digest = point["seq"], point["hash"]
            signed = crypto.verify(public, point["signature"], _message(seq, digest))
        except (ValueError, KeyError, TypeError):
            signed = False
        if not signed:
            problems.append("a checkpoint is damaged or was not signed by this Guard")
        elif seq not in hashes:
            problems.append(f"entry {seq} was checkpointed and is gone")
        elif hashes[seq] != digest:
            problems.append(f"entry {seq} was rewritten after it was checkpointed")
    return problems
