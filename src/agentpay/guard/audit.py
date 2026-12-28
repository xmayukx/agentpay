"""The record of every decision, chained so that changing it shows.

Each entry holds the hash of the one before. That alone does not catch a cut-off tail or a
rewrite from the start, so after each entry the Guard signs the latest hash and appends it
to a file outside the database. The signing key is not in the database either.

Call `append` last in a transaction, and `publish` with its result after the commit.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import crypto
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import FIRST_HASH, AuditEntry, AuditHead, utcnow
from agentpay.telemetry import RECORD

log = logging.getLogger(__name__)
SIGNING_GRACE_SECONDS = 1.0


@dataclass(frozen=True)
class Checkpoint:
    seq: int
    hash: str
    event: str = ""
    state: str = ""  # of the order, for the entries that decide one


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
    return Checkpoint(head.seq, head.hash, event, str(data.get("state", "")))


def _private_key(settings: AuditSettings) -> Ed25519PrivateKey:
    seed = base64.b64decode(settings.audit_key.get_secret_value())
    return Ed25519PrivateKey.from_private_bytes(seed)


def _message(seq: int, digest: str) -> bytes:
    return f"agentpay:audit:v1:{seq}:{digest}".encode()


def publish(settings: AuditSettings, checkpoint: Checkpoint) -> None:
    """Keep a signed copy outside the database. The entry is already committed, so a failure
    here is logged rather than raised."""
    # Counted once it is committed. Only a decision's state says more than its event does.
    state = checkpoint.state if checkpoint.event == "checkout.decided" else ""
    RECORD.labels(checkpoint.event, state).inc()
    signature = _private_key(settings).sign(_message(checkpoint.seq, checkpoint.hash))
    line = json.dumps(
        {
            "seq": checkpoint.seq,
            "hash": checkpoint.hash,
            "signature": base64.b64encode(signature).decode(),
        }
    )
    try:
        with open(settings.audit_file, "a+b") as file:
            # After a half-written line, start a new one, so that only that one is lost.
            if file.tell():
                file.seek(-1, os.SEEK_END)
                if file.read(1) != b"\n":
                    line = "\n" + line
            file.write(f"{line}\n".encode())  # appended at the end, wherever we read
    except OSError:
        log.exception("could not write the audit checkpoint for entry %s", checkpoint.seq)


async def entries_of(
    session: AsyncSession, user_id: str, limit: int, offset: int
) -> list[AuditEntry]:
    """Newest first."""
    query = select(AuditEntry).where(AuditEntry.user_id == user_id)
    query = query.order_by(AuditEntry.seq.desc()).limit(limit).offset(offset)
    return list((await session.execute(query)).scalars())


def _checkpoints(settings: AuditSettings) -> tuple[dict[int, set[str]], int]:
    """(entry -> the hashes signed for it, how many lines are damaged or not ours)."""
    public = base64.b64encode(_private_key(settings).public_key().public_bytes_raw()).decode()
    try:
        lines = Path(settings.audit_file).read_bytes().splitlines()
    except FileNotFoundError:
        lines = []
    signed_for, bad = {}, 0
    for line in filter(None, lines):
        try:
            point = json.loads(line)
            seq, digest = int(point["seq"]), str(point["hash"])
            signed = crypto.verify(public, point["signature"], _message(seq, digest))
        except (ValueError, KeyError, TypeError):
            signed = False
        if signed:
            signed_for.setdefault(seq, set()).add(digest)
        else:
            bad += 1
    return signed_for, bad


async def verify(session: AsyncSession, settings: AuditSettings) -> list[str]:
    """What is wrong with the log. An empty list means nothing was found."""
    # Checkpoints first: each is written after its entry is committed, so every entry named
    # here is already there to be read, even while the Guard is working.
    signed_for, bad = _checkpoints(settings)
    problems, hashes, previous = [], {}, FIRST_HASH
    rows = await session.stream_scalars(select(AuditEntry).order_by(AuditEntry.seq))
    expected = 1
    async for row in rows:
        gap = row.seq != expected
        if gap:
            last = row.seq - 1
            problems.append(
                f"entry {expected} is missing"
                if last == expected
                else f"entries {expected} to {last} are missing"
            )
        try:
            body = json.loads(row.body)
            linked = (body["seq"], body["user_id"]) == (row.seq, row.user_id)
            linked = linked and (gap or body["prev"] == previous)
        except (ValueError, KeyError, TypeError):
            linked = False
        if not linked or _digest(row.body) != row.hash:
            problems.append(f"entry {row.seq} was altered")
        previous = hashes[row.seq] = row.hash
        expected = row.seq + 1

    if hashes and not signed_for and not bad:
        return problems + ["there are no checkpoints to compare with"]
    if hashes.keys() - signed_for.keys():
        await asyncio.sleep(SIGNING_GRACE_SECONDS)  # one may be on its way to the file
        later, bad = _checkpoints(settings)
        signed_for |= {seq: digests for seq, digests in later.items() if seq in hashes}

    problems += ["a checkpoint is damaged or was not signed by this Guard"] * bad
    for seq, digests in sorted(signed_for.items()):
        if seq not in hashes:
            problems.append(f"entry {seq} was checkpointed and is gone")
        elif digests != {hashes[seq]}:
            problems.append(f"entry {seq} was rewritten after it was checkpointed")
    for seq in sorted(hashes.keys() - signed_for.keys()):
        problems.append(
            f"entry {seq} has no signed checkpoint: it was added outside the Guard, "
            "or the Guard stopped before signing it"
        )
    return problems
