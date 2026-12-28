"""Accounts, sign-in sessions and signing keys.

A signature only proves that the holder of some key signed. What makes it *yours* is that
the key was enrolled here, by someone signed in who also knew the password.
"""

import asyncio
import hashlib
import secrets
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agentpay.guard import audit, crypto
from agentpay.guard.config import Settings
from agentpay.guard.models import (
    LoginSession,
    SigningKey,
    Throttle,
    User,
    as_utc,
    utcnow,
)

MAX_ACTIVE_KEYS = 5
hasher = PasswordHasher()
# Checked when there is no such account, so that the reply takes as long either way.
DUMMY_HASH = hasher.hash("no account has this password")


# argon2 takes a lot of memory on purpose, so only a few run at once. Nothing waiting here
# holds a database connection.
HASHING = asyncio.Semaphore(4)


async def _hash(password: str) -> str:
    async with HASHING:
        return await asyncio.to_thread(hasher.hash, password)


async def _matches(password_hash: str, password: str) -> bool:
    async with HASHING:
        try:
            return await asyncio.to_thread(hasher.verify, password_hash, password)
        except VerificationError:
            return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def throttle_key(*parts: str) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


async def take_attempt(session: AsyncSession, key: str, limit: int, settings: Settings) -> bool:
    """Count an attempt *before* it is made, so a burst cannot outrun the count. Commits."""
    window = timedelta(seconds=settings.login_pause_seconds)
    for _ in range(3):
        now = utcnow()
        row = await session.get(Throttle, key, with_for_update=True, populate_existing=True)
        if row is not None and row.paused_until and as_utc(row.paused_until) > now:
            await session.commit()
            return False
        if row is None:
            await session.execute(delete(Throttle).where(Throttle.updated_at < now - 2 * window))
            row = Throttle(key=key, attempts=0)
            session.add(row)
        elif as_utc(row.updated_at) < now - window:
            row.attempts = 0
        row.attempts, row.updated_at, row.paused_until = row.attempts + 1, now, None
        if row.attempts >= limit:
            row.attempts, row.paused_until = 0, now + window
        try:
            await session.commit()
            return True
        except IntegrityError:  # two first attempts at once: count again
            await session.rollback()
    return False


async def register(
    session: AsyncSession, email: str, password: str, client: str, settings: Settings
) -> User:
    key = throttle_key("signup", client)
    if not await take_attempt(session, key, settings.signup_attempts, settings):
        raise HTTPException(429, "Too many new accounts from here; try again shortly")
    user = User(email=email, password_hash=await _hash(password))
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "That email is already registered") from None
    return user


async def check_password(
    session: AsyncSession, email: str, password: str, client: str, settings: Settings
) -> User | None:
    """The user, if the password is right and this client is not paused for this account."""
    key = throttle_key("password", email, client)
    allowed = await take_attempt(session, key, settings.login_attempts, settings)
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    await session.commit()  # give the connection back while the hash is worked out
    good = await _matches(user.password_hash if user and allowed else DUMMY_HASH, password)
    if not (good and user and allowed):
        return None
    await session.execute(delete(Throttle).where(Throttle.key == key))
    await session.commit()
    return user


async def login(
    session: AsyncSession, email: str, password: str, client: str, settings: Settings
) -> str:
    user = await check_password(session, email, password, client, settings)
    if user is None:
        raise HTTPException(401, "Wrong email or password, or too many attempts")
    token = secrets.token_urlsafe(32)
    await session.execute(delete(LoginSession).where(LoginSession.expires_at <= utcnow()))
    session.add(
        LoginSession(
            token_hash=_token_hash(token),
            user_id=user.id,
            expires_at=utcnow() + timedelta(hours=settings.session_hours),
        )
    )
    await session.commit()
    return token


async def user_for(session: AsyncSession, token: str) -> User | None:
    row = await session.get(LoginSession, _token_hash(token))
    if row is None or as_utc(row.expires_at) <= utcnow():
        return None
    return await session.get(User, row.user_id)


async def logout(session: AsyncSession, token: str) -> None:
    await session.execute(delete(LoginSession).where(LoginSession.token_hash == _token_hash(token)))
    await session.commit()


async def enrol_key(
    session: AsyncSession,
    user: User,
    password: str,
    public_key: str,
    signature: str,
    client: str,
    settings: Settings,
) -> SigningKey:
    user_id, email = user.id, user.email
    # A signed-in browser left open, or a stolen token, is not enough to add a key.
    if await check_password(session, email, password, client, settings) is None:
        raise HTTPException(403, "Wrong password, or too many attempts")
    if not crypto.verify(public_key, signature, crypto.enrolment_message(user_id, public_key)):
        raise HTTPException(422, "The signature does not match this key")
    # So that two enrolments cannot both pass the count.
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())
    active = await session.scalar(
        select(func.count())
        .select_from(SigningKey)
        .where(SigningKey.user_id == user_id, SigningKey.revoked_at.is_(None))
    )
    if active >= MAX_ACTIVE_KEYS:
        raise HTTPException(409, "Too many keys; revoke one first")
    key = SigningKey(user_id=user_id, public_key=public_key)
    session.add(key)
    try:
        await session.flush()
    except IntegrityError:
        raise HTTPException(409, "That key is already enrolled") from None
    point = await audit.append(
        session, user_id, "key.enrolled", {"key_id": key.id, "public_key": public_key}
    )
    await session.commit()
    audit.publish(settings, point)
    return key


async def keys_of(session: AsyncSession, user_id: str) -> list[SigningKey]:
    query = select(SigningKey).where(SigningKey.user_id == user_id).order_by(SigningKey.created_at)
    return list((await session.execute(query)).scalars())


async def revoke_key(
    session: AsyncSession, user_id: str, key_id: str, settings: Settings
) -> SigningKey:
    key = await session.get(SigningKey, key_id, with_for_update=True)
    if key is None or key.user_id != user_id:  # someone else's key looks absent
        raise HTTPException(404, "No such key")
    if key.revoked_at is None:
        key.revoked_at = utcnow()
        point = await audit.append(session, user_id, "key.revoked", {"key_id": key_id})
        await session.commit()
        audit.publish(settings, point)
    return key
