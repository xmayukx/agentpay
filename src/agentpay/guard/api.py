"""Endpoints for the signed-in user. The agent has no way to reach these."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay import ticket
from agentpay.guard import accounts, approvals, audit, mandates
from agentpay.guard.models import Checkout, Mandate, SigningKey, User


async def no_nul_characters(request: Request) -> None:
    """Postgres cannot store them, and would answer with a server error."""
    if any("\x00" in value for value in request.path_params.values()):
        raise HTTPException(422, "NUL characters are not allowed")


router = APIRouter(dependencies=[Depends(no_nul_characters)])


async def session(request: Request):
    async with request.app.state.sessionmaker() as s:
        yield s


Db = Annotated[AsyncSession, Depends(session)]


def token_of(authorization: Annotated[str, Header()] = "") -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Sign in first", {"WWW-Authenticate": "Bearer"})
    return token


Token = Annotated[str, Depends(token_of)]


async def signed_in(db: Db, token: Token) -> User:
    user = await accounts.user_for(db, token)
    if user is None:
        raise HTTPException(401, "Sign in first", {"WWW-Authenticate": "Bearer"})
    return user


Me = Annotated[User, Depends(signed_in)]


def client_of(request: Request) -> str:
    # The address that connected. A web server in front of this must be taken into account.
    return request.client.host if request.client else "unknown"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Credentials(Body):
    email: str = Field(max_length=254, pattern=r"^[^@\s\x00]+@[^@\s\x00]+$")
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def lower(cls, value: str) -> str:
        value = value.lower()
        if len(value) > 254:  # lower-casing can lengthen a string
            raise ValueError("email is too long")
        return value


class NewKey(Body):
    password: str = Field(min_length=1, max_length=128)
    public_key: str = Field(max_length=64)
    signature: str = Field(max_length=128)


def key_out(key: SigningKey) -> dict:
    return {
        "id": key.id,
        "public_key": key.public_key,
        "created_at": key.created_at,
        "revoked": key.revoked_at is not None,
    }


@router.post("/users", status_code=201)
async def register(request: Request, db: Db, body: Credentials):
    user = await accounts.register(
        db, body.email, body.password, client_of(request), request.app.state.settings
    )
    return {"id": user.id, "email": user.email}


@router.post("/sessions", status_code=201)
async def login(request: Request, db: Db, body: Credentials):
    settings = request.app.state.settings
    token = await accounts.login(db, body.email, body.password, client_of(request), settings)
    return {"token": token}


@router.delete("/sessions/current", status_code=204)
async def logout(db: Db, token: Token):
    await accounts.logout(db, token)


@router.get("/me")
async def me(user: Me):
    return {"id": user.id, "email": user.email}


@router.post("/keys", status_code=201)
async def enrol(request: Request, db: Db, user: Me, body: NewKey):
    key = await accounts.enrol_key(
        db,
        user,
        body.password,
        body.public_key,
        body.signature,
        client_of(request),
        request.app.state.settings,
    )
    return key_out(key)


@router.get("/keys")
async def keys(db: Db, user: Me):
    return [key_out(k) for k in await accounts.keys_of(db, user.id)]


@router.post("/keys/{key_id}/revoke")
async def revoke(request: Request, db: Db, user: Me, key_id: str):
    settings = request.app.state.settings
    return key_out(await accounts.revoke_key(db, user.id, key_id, settings))


class SignedMandate(Body):
    payload: str = Field(max_length=2000)  # the JSON text exactly as it was signed
    signature: str = Field(max_length=128)


async def mandate_out(db: AsyncSession, mandate: Mandate) -> dict:
    return {
        "id": mandate.id,
        "status": await mandates.status(db, mandate),
        "payload": mandate.payload,
        "signature": mandate.signature,
    }


@router.post("/mandates", status_code=201)
async def add_mandate(request: Request, response: Response, db: Db, user: Me, body: SignedMandate):
    mandate, new = await mandates.create(
        db, user.id, body.payload, body.signature, request.app.state.settings
    )
    if not new:
        response.status_code = 200
    return await mandate_out(db, mandate)


@router.get("/mandates")
async def list_mandates(
    db: Db,
    user: Me,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10**9)] = 0,
):
    found = await mandates.mandates_of(db, user.id, limit, offset)
    return [await mandate_out(db, m) for m in found]


@router.get("/mandates/{mandate_id}")
async def get_mandate(db: Db, user: Me, mandate_id: str):
    return await mandate_out(db, await mandates.get(db, user.id, mandate_id))


@router.post("/mandates/{mandate_id}/chat-ticket")
async def chat_ticket(request: Request, db: Db, user: Me, mandate_id: str):
    """Lets the chat shop against this mandate for a few minutes. Spending is still checked."""
    mandate = await mandates.get(db, user.id, mandate_id)
    try:
        await mandates.verified_terms(db, mandate)
    except mandates.Refused as refused:
        raise HTTPException(409, str(refused)) from None
    key = request.app.state.settings.ticket_key
    if key is None:
        raise HTTPException(503, "Chat is not set up on this server")
    made = ticket.make(key.get_secret_value(), user.id, mandate.id)
    return {"ticket": made, "expires_in": ticket.LIFETIME}


@router.post("/mandates/{mandate_id}/revoke")
async def revoke_mandate(request: Request, db: Db, user: Me, mandate_id: str):
    settings = request.app.state.settings
    return await mandate_out(db, await mandates.revoke(db, user.id, mandate_id, settings))


@router.get("/audit")
async def my_record(
    db: Db,
    user: Me,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10**9)] = 0,
):
    """Your own entries, newest first."""
    found = await audit.entries_of(db, user.id, limit, offset)
    return [json.loads(entry.body) | {"hash": entry.hash} for entry in found]


def order_out(row: Checkout) -> dict:
    """The Guard's own copy: nothing here was written by the agent."""
    return {
        "cart_id": row.cart_id,
        "mandate_id": row.mandate_id,
        "state": row.state,
        "reasons": row.reasons,
        "lines": row.lines,
        "total_cents": row.total_cents,
        "currency": row.currency,
        "content_hash": row.content_hash,
    }


@router.get("/orders")
async def my_orders(
    db: Db,
    user: Me,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10**9)] = 0,
):
    """Everything the agent asked to buy for you, whatever became of it, newest first."""
    query = select(Checkout).where(Checkout.user_id == user.id)
    query = query.order_by(Checkout.updated_at.desc(), Checkout.cart_id)
    rows = (await db.execute(query.limit(limit).offset(offset))).scalars()
    return [
        order_out(row) | {"order_id": row.order_id, "updated_at": row.updated_at} for row in rows
    ]


class SignedApproval(Body):
    payload: str = Field(max_length=2000)
    signature: str = Field(max_length=128)


@router.get("/approvals")
async def waiting_orders(
    db: Db,
    user: Me,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10**9)] = 0,
):
    rows = await approvals.waiting(db, user.id, limit, offset)
    return [
        order_out(row) | {"cannot_approve": await approvals.cannot_approve(db, row)} for row in rows
    ]


@router.post("/approvals/{cart_id}")
async def approve(request: Request, db: Db, user: Me, cart_id: str, body: SignedApproval):
    state = request.app.state
    row = await approvals.approve(
        db, user.id, cart_id, body.payload, body.signature, state.settings, state.policy
    )
    return order_out(row)


@router.post("/approvals/{cart_id}/reject")
async def reject(request: Request, db: Db, user: Me, cart_id: str):
    return order_out(await approvals.reject(db, user.id, cart_id, request.app.state.settings))
