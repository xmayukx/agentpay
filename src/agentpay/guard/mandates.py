"""Signed spending limits.

The browser signs the exact text it sends, so there is only one reading of what was signed.
The columns kept beside it are for listing: whatever spends money reads the limits from the
signed text, through `verified_terms`.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import audit, crypto
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import Mandate, SigningKey, User, utcnow

MAX_LIFETIME = timedelta(days=90)
MAX_CENTS = 100_000_000  # $1,000,000
MAX_LIVE_MANDATES = 20  # neither revoked nor expired

Cents = Annotated[int, Field(gt=0, le=MAX_CENTS)]
ShopId = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]


class Terms(BaseModel):
    """What the user signs. Unknown fields are refused: nothing signed is ever ignored."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    id: str = Field(pattern=r"^mnd_[0-9a-f]{32}$")  # chosen by the browser
    user_id: str = Field(pattern=r"^usr_[0-9a-f]{24}$")
    key_id: str = Field(pattern=r"^key_[0-9a-f]{24}$")
    shops: list[ShopId] = Field(min_length=1, max_length=20)
    currency: Literal["USD"]
    per_order_cents: Cents
    total_cents: Cents
    expires_at: int = Field(gt=0, lt=10**11)  # Unix seconds

    @model_validator(mode="after")
    def order_within_total(self):
        if self.per_order_cents > self.total_cents:
            raise ValueError("per_order_cents cannot be more than total_cents")
        return self

    @property
    def expiry(self) -> datetime:
        return datetime.fromtimestamp(self.expires_at, UTC)


class Refused(Exception):
    """A mandate that cannot be used, with the reason to show."""


class Expired(Refused):
    pass


def signed_message(payload: str) -> bytes:
    return f"agentpay:mandate:v1:{payload}".encode()


def _no_repeats(pairs: list[tuple]) -> dict:
    # With a repeated name, two readers can see two different limits.
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("a field appears twice")
    return dict(pairs)


def parse_signed[Signed: BaseModel](payload: str, shape: type[Signed], what: str) -> Signed:
    """Strictly: nothing signed is read loosely or ignored."""
    try:
        data = json.loads(payload, object_pairs_hook=_no_repeats)
        return shape.model_validate(data)
    except ValidationError as exc:
        where = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise Refused(f"Not a valid {what}: {where}") from None
    except (ValueError, RecursionError) as exc:
        raise Refused(f"Not a valid {what}: {exc}") from None


def parse(payload: str) -> Terms:
    return parse_signed(payload, Terms, "mandate")


async def _check_signature(
    session: AsyncSession, user_id: str, payload: str, signature: str, *, hold_key: bool = False
) -> Terms:
    terms = parse(payload)
    if terms.user_id != user_id:
        raise Refused("The mandate is for another account")
    # A shared lock: the key cannot be revoked until the caller's transaction ends.
    key = await session.get(
        SigningKey,
        terms.key_id,
        populate_existing=True,
        with_for_update={"read": True} if hold_key else None,
    )
    if key is None or key.user_id != user_id:
        raise Refused("No such signing key")
    if key.revoked_at is not None:
        raise Refused("The signing key has been revoked")
    if not crypto.verify(key.public_key, signature, signed_message(payload)):
        raise Refused("The signature does not match the mandate")
    return terms


async def verified_terms(
    session: AsyncSession, mandate: Mandate, *, hold_key: bool = False
) -> Terms:
    """The limits that may be spent against right now, or Refused saying why not.

    Spending passes `hold_key`, so that revoking the key cannot slip in before its commit.
    """
    if mandate.revoked_at is not None:
        raise Refused("The mandate has been revoked")
    terms = await _check_signature(
        session, mandate.user_id, mandate.payload, mandate.signature, hold_key=hold_key
    )
    if terms.id != mandate.id:
        raise Refused("The signature does not match the mandate")
    if terms.expiry <= utcnow():
        raise Expired("The mandate has expired")
    return terms


async def create(
    session: AsyncSession, user_id: str, payload: str, signature: str, settings: AuditSettings
) -> tuple[Mandate, bool]:
    """(mandate, whether it is new). Sending the same one again changes nothing."""

    async def existing(mandate_id: str) -> Mandate | None:
        found = await session.get(Mandate, mandate_id, populate_existing=True)
        if found and (found.user_id, found.payload) != (user_id, payload):
            raise HTTPException(409, "That mandate id is already used")
        return found

    try:
        # A stored one is returned as it is, even if its key has been revoked since.
        stored = await session.get(Mandate, parse(payload).id)
        sent = (user_id, payload, signature)
        if stored and (stored.user_id, stored.payload, stored.signature) == sent:
            return stored, False
        terms = await _check_signature(session, user_id, payload, signature)
    except Refused as refused:
        raise HTTPException(422, str(refused)) from None
    # So that two new mandates cannot both pass the count.
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())
    if found := await existing(terms.id):
        return found, False
    now = utcnow()
    if not now < terms.expiry <= now + MAX_LIFETIME:
        raise HTTPException(422, f"Expiry must be within the next {MAX_LIFETIME.days} days")
    live = await session.scalar(
        select(func.count())
        .select_from(Mandate)
        .where(Mandate.user_id == user_id, Mandate.revoked_at.is_(None), Mandate.expires_at > now)
    )
    if live >= MAX_LIVE_MANDATES:
        raise HTTPException(409, "Too many live mandates; revoke one first")
    mandate = Mandate(
        id=terms.id,
        user_id=user_id,
        key_id=terms.key_id,
        payload=payload,
        signature=signature,
        expires_at=terms.expiry,
    )
    session.add(mandate)
    try:
        point = await audit.append(
            session, user_id, "mandate.added", {"mandate_id": terms.id, "payload": payload}
        )
        await session.commit()
    except IntegrityError:  # the same one arrived twice at once
        await session.rollback()
        if found := await existing(terms.id):
            return found, False
        raise
    audit.publish(settings, point)
    return mandate, True


async def status(session: AsyncSession, mandate: Mandate) -> str:
    if mandate.revoked_at is not None:
        return "revoked"
    try:
        await verified_terms(session, mandate)
    except Expired:
        return "expired"
    except Refused:
        return "unusable"  # its key was revoked, or the row was altered
    return "active"


async def mandates_of(
    session: AsyncSession, user_id: str, limit: int, offset: int
) -> list[Mandate]:
    """Newest first."""
    query = select(Mandate).where(Mandate.user_id == user_id)
    query = query.order_by(Mandate.created_at.desc(), Mandate.id).limit(limit).offset(offset)
    return list((await session.execute(query)).scalars())


async def get(session: AsyncSession, user_id: str, mandate_id: str, *, lock=False) -> Mandate:
    # A locked read must be a fresh one, not what this session loaded earlier.
    mandate = await session.get(
        Mandate, mandate_id, with_for_update=lock or None, populate_existing=lock
    )
    if mandate is None or mandate.user_id != user_id:  # someone else's looks absent
        raise HTTPException(404, "No such mandate")
    return mandate


async def revoke(
    session: AsyncSession, user_id: str, mandate_id: str, settings: AuditSettings
) -> Mandate:
    mandate = await get(session, user_id, mandate_id, lock=True)
    if mandate.revoked_at is None:
        mandate.revoked_at = utcnow()
        data = {"mandate_id": mandate_id}
        point = await audit.append(session, user_id, "mandate.revoked", data)
        await session.commit()
        audit.publish(settings, point)
    return mandate
