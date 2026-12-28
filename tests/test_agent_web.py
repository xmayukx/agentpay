import asyncio
import json
import time
from types import SimpleNamespace

import httpx
import httpx2
import pytest
from anthropic import APIConnectionError
from conftest import AGENT, bearer
from test_agent_loop import Model, say, use
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import CHECKOUT_KEY, mandate, world  # noqa: F401  (fixtures)
from test_guard_pay import FakeConduit

from agentpay import ticket
from agentpay.agent import web
from agentpay.agent.config import WebSettings
from agentpay.agent.web import create_app
from agentpay.guard.config import Settings

KEY = "t" * 40


def server(world, model, **more):  # noqa: F811
    settings = WebSettings(
        SHOP_AGENT_KEY=AGENT, GUARD_AGENT_KEY=CHECKOUT_KEY, GUARD_TICKET_KEY=KEY, **more
    )
    shop = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=world.shop_app),
        base_url="http://shop",
        headers=bearer(AGENT),
    )
    checkout = world.agent(conduit=FakeConduit())
    checkout.headers.update(bearer(CHECKOUT_KEY))
    app = create_app(settings, claude=model.claude(), shop=shop, guard=checkout)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://agent")


def events(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line]


async def send(client, token, message="Hi"):
    return await client.post("/chat", json={"ticket": token, "message": message})


async def test_a_ticket_lets_the_chat_shop_and_remember(world, guard):  # noqa: F811
    _, m = await mandate(guard)
    model = Model(
        ([use("add_to_cart", product_id="shoe-road")], "tool_use"),
        lambda request: (
            [
                use(
                    "request_checkout",
                    cart_id=json.loads(request["messages"][-1]["content"][0]["content"])["id"],
                )
            ],
            "tool_use",
        ),
        ([say("Bought.")], "end_turn"),
    )
    client, token = server(world, model), ticket.make(KEY, "usr_a", m)
    steps = events(await send(client, token, "Buy running shoes"))
    assert [s["type"] for s in steps][-3:] == ["tool_result", "text", "done"]
    assert '"paid"' in steps[-3]["output"]
    events(await send(client, token, "Thanks"))
    assert model.requests[-1]["messages"][0]["content"] == "Buy running shoes"

    reset = await client.post("/chat/reset", json={"ticket": token})
    assert reset.status_code == 204
    events(await send(client, token, "Again"))
    assert model.requests[-1]["messages"] == [{"role": "user", "content": "Again"}]


async def test_one_users_conversation_is_not_anothers(world):  # noqa: F811
    model = Model(([say("Hello.")], "end_turn"))
    client = server(world, model)
    events(await send(client, ticket.make(KEY, "usr_a", "mnd_" + "1" * 32), "mine"))
    events(await send(client, ticket.make(KEY, "usr_b", "mnd_" + "1" * 32), "theirs"))
    assert model.requests[-1]["messages"] == [{"role": "user", "content": "theirs"}]


async def test_a_forged_or_old_ticket_reaches_nothing(world):  # noqa: F811
    model = Model(([say("Hello.")], "end_turn"))
    client = server(world, model)
    good = ticket.make(KEY, "usr_a", "mnd_" + "1" * 32)
    body = ticket.make(KEY, "usr_b", "mnd_" + "1" * 32).split(".")[0]
    for bad in (
        "",
        "nonsense",
        good + "0",
        f"{body}.{good.split('.')[1]}",  # someone else's claims under this signature
        ticket.make("x" * 40, "usr_a", "mnd_" + "1" * 32),
        ticket.make(KEY, "usr_a", "mnd_" + "1" * 32, now=time.time() - 601),
        "\u00e9.\u00e9",
    ):
        assert (await send(client, bad)).status_code == 401, bad
    assert model.requests == []
    assert (await client.post("/approvals/x", json={})).status_code == 404


async def test_one_message_at_a_time(world):  # noqa: F811
    release = asyncio.Event()

    class Slow(Model):
        async def __call__(self, request):
            await release.wait()
            return Model.__call__(self, request)

    client = server(world, Slow(([say("Hello.")], "end_turn")))
    token = ticket.make(KEY, "usr_a", "mnd_" + "1" * 32)
    first = asyncio.create_task(send(client, token))
    await asyncio.sleep(0.2)
    assert (await send(client, token)).status_code == 409
    assert (await client.post("/chat/reset", json={"ticket": token})).status_code == 409
    release.set()
    events(await first)
    events(await send(client, token))  # free again


async def test_the_guard_gives_tickets_only_for_your_live_mandates(world, guard):  # noqa: F811
    who, m = await mandate(guard)
    url = f"/mandates/{m}/chat-ticket"
    off = await guard.post(url, headers=who["headers"])
    assert off.status_code == 503  # no ticket key set

    app = guard._transport.app
    app.state.settings = Settings(ticket_key=KEY)
    made = (await guard.post(url, headers=who["headers"])).json()["ticket"]
    assert ticket.read(KEY, made) == (who["user_id"], m)
    other, _ = await mandate(guard, email="b@example.com", id="mnd_" + "5" * 32)
    assert (await guard.post(url, headers=other["headers"])).status_code == 404
    assert (await guard.post(url)).status_code == 401
    await guard.post(f"/mandates/{m}/revoke", headers=who["headers"])
    assert (await guard.post(url, headers=who["headers"])).status_code == 409


class Broken(Model):
    """A client whose request fails the way the SDK would raise it."""

    def __init__(self, failure):
        super().__init__(([say("Hello.")], "end_turn"))
        self.failure = failure

    def claude(self):
        def stream(**request):
            raise self.failure

        return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))


@pytest.mark.parametrize(
    "failure, says",
    [
        (APIConnectionError(request=httpx2.Request("POST", "http://x")), web.NO_ANSWER),
        (TypeError("Could not resolve authentication method"), web.NO_SIGN_IN),
    ],
)
async def test_when_claude_cannot_be_asked_the_stream_says_why(world, failure, says):  # noqa: F811
    client = server(world, Broken(failure))
    token = ticket.make(KEY, "usr_a", "mnd_" + "1" * 32)
    for _ in range(2):  # and the chat is free again afterwards
        assert events(await send(client, token)) == [{"type": "error", "message": says}]


async def test_a_browser_that_leaves_at_once_does_not_lock_the_chat(world):  # noqa: F811
    client = server(world, Model(([say("Hello.")], "end_turn")))
    token = ticket.make(KEY, "usr_a", "mnd_" + "1" * 32)
    body = json.dumps({"ticket": token, "message": "Hi"}).encode()
    incoming = [{"type": "http.request", "body": body}, {"type": "http.disconnect"}]

    async def receive():
        return incoming.pop(0) if incoming else {"type": "http.disconnect"}

    async def send_nothing(message):
        pass

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}}
    scope |= {"method": "POST", "path": "/chat", "raw_path": b"/chat", "query_string": b""}
    scope |= {"headers": [(b"content-type", b"application/json")], "root_path": ""}
    await client._transport.app(scope, receive, send_nothing)
    await asyncio.sleep(0.5)
    events(await send(client, token))


async def test_messages_are_limited_and_a_long_history_starts_over(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(web, "HISTORY", 2)
    model = Model(([say("Hello.")], "end_turn"))
    client = server(world, model, AGENT_MESSAGES_PER_HOUR=3)
    token = ticket.make(KEY, "usr_a", "mnd_" + "1" * 32)
    events(await send(client, token, "one"))
    events(await send(client, token, "two"))
    third = events(await send(client, token, "three"))
    assert third[0] == {"type": "restarted"}
    assert model.requests[-1]["messages"] == [{"role": "user", "content": "three"}]
    assert (await send(client, token)).status_code == 429
    # A second mandate is the same user.
    assert (await send(client, ticket.make(KEY, "usr_a", "mnd_" + "2" * 32))).status_code == 429
