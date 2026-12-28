import asyncio
import base64
from datetime import timedelta

import httpx
import pytest
from conftest import POSTGRES, bearer
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select, update

from agentpay.db import make_engine, make_sessionmaker
from agentpay.guard import accounts
from agentpay.guard.config import Settings
from agentpay.guard.crypto import enrolment_message, is_weak_key
from agentpay.guard.main import create_app
from agentpay.guard.models import Base, LoginSession, Throttle, User, utcnow

PASSWORD = "correct horse battery"


@pytest.fixture
async def guard_db(tmp_path):
    engine = make_engine(POSTGRES or f"sqlite+aiosqlite:///{tmp_path / 'guard.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield make_sessionmaker(engine)
    await engine.dispose()


def allow_everything(request):
    return httpx.Response(200, json={"result": {"deny": []}})


@pytest.fixture
async def guard(guard_db):
    policy = httpx.AsyncClient(
        transport=httpx.MockTransport(allow_everything), base_url="http://opa"
    )
    app = create_app(Settings(login_attempts=3), sessionmaker=guard_db, policy=policy)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def sign_up(guard, email="a@example.com"):
    r = await guard.post("/users", json={"email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def sign_in(guard, email="a@example.com", password=PASSWORD):
    return await guard.post("/sessions", json={"email": email, "password": password})


async def member(guard, email="a@example.com"):
    """(user id, auth headers) of a new signed-in user."""
    user_id = await sign_up(guard, email)
    return user_id, bearer((await sign_in(guard, email)).json()["token"])


def new_key():
    private = Ed25519PrivateKey.generate()
    public = base64.b64encode(private.public_key().public_bytes_raw()).decode()
    return private, public


def proof(private, user_id, public) -> str:
    return base64.b64encode(private.sign(enrolment_message(user_id, public))).decode()


async def enrol(guard, headers, user_id, password=PASSWORD, key=None):
    private, public = key or new_key()
    body = {
        "password": password,
        "public_key": public,
        "signature": proof(private, user_id, public),
    }
    return await guard.post("/keys", json=body, headers=headers)


async def test_sign_up_in_and_out(guard):
    user_id, headers = await member(guard)
    assert (await guard.get("/me", headers=headers)).json()["id"] == user_id
    assert (await guard.delete("/sessions/current", headers=headers)).status_code == 204
    assert (await guard.get("/me", headers=headers)).status_code == 401


async def test_email_is_one_account_whatever_its_case(guard):
    await sign_up(guard, "a@example.com")
    r = await guard.post("/users", json={"email": "A@Example.com", "password": PASSWORD})
    assert r.status_code == 409


async def test_neither_the_password_nor_the_token_is_stored(guard, guard_db):
    _, headers = await member(guard)
    async with guard_db() as s:
        user = (await s.execute(select(User))).scalar_one()
        session = (await s.execute(select(LoginSession))).scalar_one()
    assert PASSWORD not in user.password_hash and user.password_hash.startswith("$argon2")
    assert session.token_hash not in headers["Authorization"]


async def test_an_invalid_request_does_not_echo_the_password(guard):
    r = await guard.post("/users", json={"email": "not-an-email", "password": "hunter2"})
    assert r.status_code == 422 and "hunter2" not in r.text


async def test_wrong_logins_look_alike_and_pause_the_account(guard, guard_db):
    await sign_up(guard)
    unknown = await sign_in(guard, "nobody@example.com")
    for _ in range(3):
        wrong = await sign_in(guard, password="wrong password here")
        assert (wrong.status_code, wrong.json()) == (401, unknown.json())
    assert (await sign_in(guard)).status_code == 401  # paused, even with the right one
    async with guard_db() as s:
        await s.execute(update(Throttle).values(paused_until=utcnow() - timedelta(seconds=1)))
        await s.commit()
    assert (await sign_in(guard)).status_code == 201


async def test_an_expired_session_is_signed_out(guard, guard_db):
    _, headers = await member(guard)
    async with guard_db() as s:
        await s.execute(update(LoginSession).values(expires_at=utcnow()))
        await s.commit()
    assert (await guard.get("/me", headers=headers)).status_code == 401


async def test_enrol_list_and_revoke_a_key(guard):
    user_id, headers = await member(guard)
    key = (await enrol(guard, headers, user_id)).json()
    assert [k["revoked"] for k in (await guard.get("/keys", headers=headers)).json()] == [False]
    r = await guard.post(f"/keys/{key['id']}/revoke", headers=headers)
    assert r.json()["revoked"] is True


async def test_a_session_alone_cannot_add_a_key(guard):
    user_id, headers = await member(guard)
    assert (await enrol(guard, headers, user_id, password="wrong")).status_code == 403
    assert (await enrol(guard, {}, user_id)).status_code == 401
    assert (await guard.get("/keys", headers=headers)).json() == []


async def test_guessing_the_password_at_enrolment_pauses_it_too(guard):
    user_id, headers = await member(guard)
    for _ in range(3):
        await enrol(guard, headers, user_id, password="wrong")
    assert (await enrol(guard, headers, user_id)).status_code == 403


async def test_the_enroller_must_hold_the_private_key(guard):
    user_id, headers = await member(guard)
    _, someone_elses = new_key()
    mine, _ = new_key()
    r = await enrol(guard, headers, user_id, key=(mine, someone_elses))
    assert r.status_code == 422


async def test_a_proof_made_for_one_account_fails_on_another(guard):
    first, _ = await member(guard, "a@example.com")
    _, headers = await member(guard, "b@example.com")
    assert (await enrol(guard, headers, first)).status_code == 422


@pytest.mark.parametrize("public", ["", "not base64!", base64.b64encode(b"short").decode()])
async def test_a_malformed_key_is_refused(guard, public):
    _, headers = await member(guard)
    body = {"password": PASSWORD, "public_key": public, "signature": "A" * 88}
    assert (await guard.post("/keys", json=body, headers=headers)).status_code == 422


async def test_a_key_belongs_to_one_account_and_stays_hidden_from_others(guard):
    key = new_key()
    first, mine = await member(guard, "a@example.com")
    second, theirs = await member(guard, "b@example.com")
    key_id = (await enrol(guard, mine, first, key=key)).json()["id"]
    assert (await enrol(guard, theirs, second, key=key)).status_code == 409
    assert (await guard.get("/keys", headers=theirs)).json() == []
    assert (await guard.post(f"/keys/{key_id}/revoke", headers=theirs)).status_code == 404


async def test_there_is_a_limit_on_active_keys(guard):
    user_id, headers = await member(guard)
    answers = [(await enrol(guard, headers, user_id)).status_code for _ in range(6)]
    assert answers == [201] * 5 + [409]


async def test_a_strangers_guesses_do_not_lock_the_owner_out(guard, guard_db):
    await sign_up(guard)
    app = create_app(Settings(login_attempts=3), sessionmaker=guard_db)
    stranger = httpx.ASGITransport(app=app, client=("203.0.113.9", 1))
    async with httpx.AsyncClient(transport=stranger, base_url="http://test") as other:
        for _ in range(5):
            await sign_in(other, password="wrong password here")
        assert (await sign_in(other)).status_code == 401
    assert (await sign_in(guard)).status_code == 201


@pytest.mark.skipif(not POSTGRES, reason="SQLite has no row locks")
async def test_a_burst_of_guesses_gets_only_the_allowed_tries(guard, monkeypatch):
    await sign_up(guard)
    checked = []
    real = accounts._matches

    async def counting(password_hash, password):
        checked.append(password_hash != accounts.DUMMY_HASH)
        return await real(password_hash, password)

    monkeypatch.setattr(accounts, "_matches", counting)
    await asyncio.gather(*(sign_in(guard, password="wrong password here") for _ in range(12)))
    assert sum(checked) == 3


async def test_sign_ups_from_one_client_are_limited(guard_db):
    app = create_app(Settings(signup_attempts=2), sessionmaker=guard_db)
    transport = httpx.ASGITransport(app=app)
    codes = []
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for n in range(3):
            body = {"email": f"{n}@example.com", "password": PASSWORD}
            codes.append((await client.post("/users", json=body)).status_code)
    assert codes == [201, 201, 429]


async def test_an_email_that_grows_when_lowercased_is_refused(guard):
    body = {"email": "\u0130" * 200 + "@x.c", "password": PASSWORD}
    assert (await guard.post("/users", json=body)).status_code == 422


@pytest.mark.parametrize(
    "point",
    [
        (1).to_bytes(32, "little"),  # the identity
        (0).to_bytes(32, "little"),  # order 4
        (2**255 - 20).to_bytes(32, "little"),  # order 2
        (2**255 - 19).to_bytes(32, "little"),  # not a canonical encoding
    ],
)
async def test_a_key_that_proves_nothing_is_refused(guard, point):
    _, headers = await member(guard)
    body = {
        "password": PASSWORD,
        "public_key": base64.b64encode(point).decode(),
        "signature": base64.b64encode((1).to_bytes(32, "little") + bytes(32)).decode(),
    }
    assert (await guard.post("/keys", json=body, headers=headers)).status_code == 422


def test_real_keys_are_not_called_weak():
    for _ in range(200):
        public = Ed25519PrivateKey.generate().public_key().public_bytes_raw()
        assert not is_weak_key(public)
