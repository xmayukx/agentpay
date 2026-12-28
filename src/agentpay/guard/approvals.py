"""Your yes, or no, to one order that is over the limit for a single order.

An approval signs exactly what the Guard will buy: the cart's fingerprint, total and mandate,
with a short expiry. It lifts only the per-order limit; the mandate's total still holds.
It moves no money here: the reservation it makes is paid by the recovery worker.
"""

from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.cart_hash import content_hash
from agentpay.guard import audit, crypto, mandates
from agentpay.guard.checkout import APPROVAL_NEEDED, REJECTED, RESERVED, dollars, held
from agentpay.guard.config import AuditSettings
from agentpay.guard.models import Checkout, Mandate, SigningKey, utcnow

MAX_LIFETIME = timedelta(hours=1)
REJECTED_BY_YOU = "You rejected this order"


class Approval(BaseModel):
    """What the user signs."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    user_id: str = Field(pattern=r"^usr_[0-9a-f]{24}$")
    key_id: str = Field(pattern=r"^key_[0-9a-f]{24}$")
    mandate_id: str = Field(pattern=r"^mnd_[0-9a-f]{32}$")
    cart_id: str = Field(pattern=r"^cart_[0-9a-f]{24}$")
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    total_cents: int = Field(gt=0)
    currency: Literal["USD"]
    expires_at: int = Field(gt=0, lt=10**11)  # Unix seconds


def signed_message(payload: str) -> bytes:
    return f"agentpay:approval:v1:{payload}".encode()


async def waiting(session: AsyncSession, user_id: str) -> list[Checkout]:
    query = select(Checkout).where(Checkout.user_id == user_id, Checkout.state == APPROVAL_NEEDED)
    return list((await session.execute(query.order_by(Checkout.updated_at))).scalars())


async def _locked(session: AsyncSession, user_id: str, cart_id: str) -> tuple[Mandate, Checkout]:
    """The order and its mandate, locked in the same order as a checkout locks them."""
    found = await session.get(Checkout, cart_id)
    if found is None or found.user_id != user_id:  # someone else's looks absent
        raise HTTPException(404, "No such order")
    mandate = await session.get(
        Mandate, found.mandate_id, with_for_update=True, populate_existing=True
    )
    row = await session.get(Checkout, cart_id, with_for_update=True, populate_existing=True)
    if row.user_id != user_id or row.mandate_id != mandate.id:
        raise HTTPException(409, "The order changed; look at it again")
    return mandate, row


async def approve(
    session: AsyncSession,
    user_id: str,
    cart_id: str,
    payload: str,
    signature: str,
    settings: AuditSettings,
) -> Checkout:
    mandate, row = await _locked(session, user_id, cart_id)
    if (row.approval_payload, row.approval_signature) == (payload, signature):
        await session.commit()
        return row  # sent twice: it has already counted once
    if row.state != APPROVAL_NEEDED:
        raise HTTPException(409, "This order is not waiting for your approval")

    try:
        approval = mandates.parse_signed(payload, Approval, "approval")
        terms = await mandates.verified_terms(session, mandate, hold_key=True)
    except mandates.Refused as refused:
        raise HTTPException(422, str(refused)) from None
    key = await session.get(
        SigningKey, approval.key_id, with_for_update={"read": True}, populate_existing=True
    )
    if key is None or key.user_id != user_id or key.revoked_at is not None:
        raise HTTPException(422, "No such active signing key")
    if not crypto.verify(key.public_key, signature, signed_message(payload)):
        raise HTTPException(422, "The signature does not match the approval")

    signed = (approval.user_id, approval.cart_id, approval.mandate_id, approval.content_hash)
    if signed != (user_id, cart_id, mandate.id, row.content_hash) or (
        approval.total_cents,
        approval.currency,
    ) != (row.total_cents, row.currency):
        raise HTTPException(422, "The approval is not for this order")
    # What you were shown is what the fingerprint stands for.
    if content_hash(cart_id, row.lines, row.total_cents, row.currency) != row.content_hash:
        raise HTTPException(422, "The stored order no longer matches its fingerprint")
    now = utcnow()
    if not now < datetime.fromtimestamp(approval.expires_at, UTC) <= now + MAX_LIFETIME:
        raise HTTPException(422, "The approval has expired, or lasts more than an hour")
    remaining = terms.total_cents - await held(session, mandate.id)
    if row.total_cents > remaining:
        raise HTTPException(
            409,
            f"{dollars(row.total_cents)} is more than the {dollars(max(remaining, 0))} "
            "left in the budget",
        )

    row.state, row.reasons, row.updated_at = RESERVED, [], now
    row.approval_payload, row.approval_signature = payload, signature
    row.approval_key_id = key.id
    row.next_try_at = now  # for the worker to pay straight away
    data = {"cart_id": cart_id, "mandate_id": mandate.id, "payload": payload}
    point = await audit.append(session, user_id, "approval.given", data)
    await session.commit()
    audit.publish(settings, point)
    return row


async def reject(
    session: AsyncSession, user_id: str, cart_id: str, settings: AuditSettings
) -> Checkout:
    """Final: the agent cannot ask about this cart again and get another answer."""
    mandate, row = await _locked(session, user_id, cart_id)
    if row.state == REJECTED:
        await session.commit()
        return row
    if row.state != APPROVAL_NEEDED:
        raise HTTPException(409, "This order is not waiting for your approval")
    row.state, row.reasons, row.updated_at = REJECTED, [REJECTED_BY_YOU], utcnow()
    data = {"cart_id": cart_id, "mandate_id": mandate.id}
    point = await audit.append(session, user_id, "approval.rejected", data)
    await session.commit()
    audit.publish(settings, point)
    return row
