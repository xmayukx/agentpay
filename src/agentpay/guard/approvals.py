"""Your yes, or no, to one order that is over the limit for a single order.

An approval signs exactly what the Guard will buy: the cart's fingerprint, total and mandate,
with a short expiry. It lifts only the per-order limit; the mandate's total still holds.
It moves no money here: the reservation it makes is paid by the recovery worker.
"""

from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import audit, crypto, mandates, policy, shop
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


def _verify(key: SigningKey | None, user_id: str, payload: str, signature: str) -> Approval:
    """The signed approval, or Refused. Its contents still have to be matched to the order."""
    approval = mandates.parse_signed(payload, Approval, "approval")
    if key is None or key.user_id != user_id or key.id != approval.key_id:
        raise mandates.Refused("No such active signing key")
    if key.revoked_at is not None:
        raise mandates.Refused("The key that approved this order has been revoked")
    if not crypto.verify(key.public_key, signature, signed_message(payload)):
        raise mandates.Refused("The signature does not match the approval")
    return approval


def _is_for(approval: Approval, row: Checkout) -> bool:
    return (
        approval.user_id,
        approval.cart_id,
        approval.mandate_id,
        approval.content_hash,
        approval.total_cents,
        approval.currency,
    ) == (
        row.user_id,
        row.cart_id,
        row.mandate_id,
        row.content_hash,
        row.total_cents,
        row.currency,
    )


async def why_no_longer(session: AsyncSession, row: Checkout) -> str | None:
    """Asked again just before money is taken: does the stored approval still stand?"""
    approval_key = await session.get(SigningKey, row.approval_key_id, populate_existing=True)
    try:
        approval = _verify(approval_key, row.user_id, row.approval_payload, row.approval_signature)
    except mandates.Refused as refused:
        return str(refused)
    if not _is_for(approval, row):
        return "The approval is not for this order"
    if datetime.fromtimestamp(approval.expires_at, UTC) <= utcnow():
        return "The approval expired before the money could be taken"
    return None


async def waiting(session: AsyncSession, user_id: str, limit: int, offset: int) -> list[Checkout]:
    """Newest first."""
    query = select(Checkout).where(Checkout.user_id == user_id, Checkout.state == APPROVAL_NEEDED)
    query = query.order_by(Checkout.updated_at.desc(), Checkout.cart_id)
    return list((await session.execute(query.limit(limit).offset(offset))).scalars())


def _over_budget(row: Checkout, total_cents: int, held_cents: int) -> str | None:
    remaining = total_cents - held_cents
    if row.total_cents <= remaining:
        return None
    return (
        f"{dollars(row.total_cents)} is more than the {dollars(max(remaining, 0))} "
        "left in the budget"
    )


async def cannot_approve(session: AsyncSession, row: Checkout) -> str | None:
    """Why approving would fail now, so it can be shown beside the order."""
    mandate = await session.get(Mandate, row.mandate_id)
    try:
        terms = await mandates.verified_terms(session, mandate)
    except mandates.Refused as refused:
        return str(refused)
    return _over_budget(row, terms.total_cents, await held(session, mandate.id))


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


def _as_order(row: Checkout) -> shop.Order:
    """The stored order, which must still match its fingerprint: it is what you were shown."""
    try:
        return shop.Order(
            id=row.order_id,
            cart_id=row.cart_id,
            lines=row.lines,
            total_cents=row.total_cents,
            currency=row.currency,
            content_hash=row.content_hash,
        )
    except ValidationError:
        raise HTTPException(422, "The stored order no longer matches its fingerprint") from None


async def _house_rules(
    session: AsyncSession, user_id: str, cart_id: str, policy_client: httpx.AsyncClient
) -> None:
    """The rules may have changed while the order waited. Asked with no locks held."""
    row = await session.get(Checkout, cart_id)
    if row is None or row.user_id != user_id or row.state != APPROVAL_NEEDED:
        await session.commit()
        return  # the locked part below answers these
    order = _as_order(row)
    await session.commit()
    try:
        denied = await policy.house_rules(policy_client, order)
    except policy.PolicyUnavailable:
        raise HTTPException(503, "The policy engine did not answer; nothing was approved") from None
    if denied:
        raise HTTPException(409, "; ".join(denied))


async def approve(
    session: AsyncSession,
    user_id: str,
    cart_id: str,
    payload: str,
    signature: str,
    settings: AuditSettings,
    policy_client: httpx.AsyncClient,
) -> Checkout:
    await _house_rules(session, user_id, cart_id, policy_client)
    mandate, row = await _locked(session, user_id, cart_id)
    if (row.approval_payload, row.approval_signature) == (payload, signature):
        await session.commit()
        return row  # sent twice: it has already counted once
    if row.state != APPROVAL_NEEDED:
        raise HTTPException(409, "This order is not waiting for your approval")

    try:
        key_id = mandates.parse_signed(payload, Approval, "approval").key_id
        terms = await mandates.verified_terms(session, mandate, hold_key=True)
        key = await session.get(
            SigningKey, key_id, with_for_update={"read": True}, populate_existing=True
        )
        approval = _verify(key, user_id, payload, signature)
    except mandates.Refused as refused:
        raise HTTPException(422, str(refused)) from None
    if not _is_for(approval, row):
        raise HTTPException(422, "The approval is not for this order")
    _as_order(row)  # again, under the lock
    now = utcnow()
    if not now < datetime.fromtimestamp(approval.expires_at, UTC) <= now + MAX_LIFETIME:
        raise HTTPException(422, "The approval has expired, or lasts more than an hour")
    if problem := _over_budget(row, terms.total_cents, await held(session, mandate.id)):
        raise HTTPException(409, problem)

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
