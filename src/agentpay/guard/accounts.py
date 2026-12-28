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

from agentpay.guard import crypto
from agentpay.guard.config import Settings
from agentpay.guard.models import LoginSession, SigningKey, User, as_utc, utcnow

MAX_ACTIVE_KEYS = 5
hasher = PasswordHasher()
# Checked when there is no such account, so that the reply takes as long either way.
DUMMY_HASH = hasher.hash("no account has this password")


async def _matches(password_hash: str, password: str) -> bool:
    try:  # argon2 is slow on purpose: keep it off the event loop
        return await asyncio.to_thread(hasher.verify, password_hash, password)
    except VerificationError:
        return False


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def register(session: AsyncSession, email: str, password: str) -> User:
    user = User(email=email, password_hash=await asyncio.to_thread(hasher.hash, password))
    session.add(user)
    try:
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "That email is already registered") from None
    return user


async def check_password(
    session: AsyncSession, user: User | None, password: str, settings: Settings
) -> bool:
    """Counts failures and pauses the account. `user` must be locked. Commits."""
    paused = user is not None and user.paused_until and as_utc(user.paused_until) > utcnow()
    good = await _matches(user.password_hash if user and not paused else DUMMY_HASH, password)
    if user is None or paused:
        return False
    if good:
        user.failed_logins, user.paused_until = 0, None
    else:
        user.failed_logins += 1
        if user.failed_logins >= settings.login_attempts:
            user.failed_logins = 0
            user.paused_until = utcnow() + timedelta(seconds=settings.login_pause_seconds)
    await session.commit()
    return good


async def login(session: AsyncSession, email: str, password: str, settings: Settings) -> str:
    user = (
        await session.execute(select(User).where(User.email == email).with_for_update())
    ).scalar_one_or_none()
    if not await check_password(session, user, password, settings):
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
    user_id: str,
    password: str,
    public_key: str,
    signature: str,
    settings: Settings,
) -> SigningKey:
    async def locked_user() -> User:
        query = select(User).where(User.id == user_id).with_for_update()
        return (await session.execute(query.execution_options(populate_existing=True))).scalar_one()

    # A signed-in browser left open, or a stolen token, is not enough to add a key.
    if not await check_password(session, await locked_user(), password, settings):
        raise HTTPException(403, "Wrong password, or too many attempts")
    if not crypto.verify(public_key, signature, crypto.enrolment_message(user_id, public_key)):
        raise HTTPException(422, "The signature does not match this key")
    await locked_user()  # so that two enrolments cannot both pass the count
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
        await session.commit()
    except IntegrityError:
        raise HTTPException(409, "That key is already enrolled") from None
    return key


async def keys_of(session: AsyncSession, user_id: str) -> list[SigningKey]:
    query = select(SigningKey).where(SigningKey.user_id == user_id).order_by(SigningKey.created_at)
    return list((await session.execute(query)).scalars())


async def revoke_key(session: AsyncSession, user_id: str, key_id: str) -> SigningKey:
    key = await session.get(SigningKey, key_id, with_for_update=True)
    if key is None or key.user_id != user_id:  # someone else's key looks absent
        raise HTTPException(404, "No such key")
    key.revoked_at = key.revoked_at or utcnow()
    await session.commit()
    return key
