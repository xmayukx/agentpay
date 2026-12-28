import sys

import httpx
import pytest
from conftest import AGENT, bearer
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from pydantic import ValidationError
from test_guard_accounts import guard, guard_db  # noqa: F401  (fixtures)
from test_guard_checkout import CHECKOUT_KEY, mandate, world  # noqa: F401  (fixtures)
from test_guard_pay import FakeConduit

from agentpay.agent.config import ToolSettings
from agentpay.agent.mcp_server import build_server
from agentpay.shop.models import Product

TOOLS = ["add_to_cart", "request_checkout", "search_products"]


def shop_as_agent(world):  # noqa: F811
    transport = httpx.ASGITransport(app=world.shop_app)
    return httpx.AsyncClient(transport=transport, base_url="http://shop", headers=bearer(AGENT))


async def tools(world, guard, *, shop=None, checkout=None):  # noqa: F811
    _, mandate_id = await mandate(guard)
    if checkout is None:
        checkout = world.agent(conduit=FakeConduit())
    checkout.headers.update(bearer(CHECKOUT_KEY))
    return build_server(shop=shop or shop_as_agent(world), guard=checkout, mandate_id=mandate_id)


async def call(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content[0].text
    data = result.structured_content
    return data["result"] if set(data) == {"result"} else data


async def error(client, tool, **arguments) -> str:
    result = await client.call_tool(tool, arguments)
    assert result.is_error
    return result.content[0].text


async def buy(client, product_id, quantity=1) -> dict:
    cart = await call(client, "add_to_cart", product_id=product_id, quantity=quantity)
    return await call(client, "request_checkout", cart_id=cart["id"])


async def test_there_are_three_tools_and_none_names_a_price_or_a_limit(world, guard):  # noqa: F811
    async with Client(await tools(world, guard)) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    assert sorted(listed) == TOOLS
    assert list(listed["request_checkout"].input_schema["properties"]) == ["cart_id"]


async def test_find_add_and_buy(world, guard):  # noqa: F811
    async with Client(await tools(world, guard)) as client:
        found = await call(client, "search_products", query="shoe", max_price_cents=8000)
        assert [p["id"] for p in found] == ["shoe-road"]
        decision = await buy(client, "shoe-road")
    assert (decision["state"], decision["total_cents"]) == ("paid", 6400)


async def test_the_most_a_fooled_model_can_do_is_shop_within_the_limits(world, guard):  # noqa: F811
    async with Client(await tools(world, guard)) as client:
        assert (await buy(client, "shoe-trail"))["state"] == "approval_needed"
        assert (await buy(client, "gift-card"))["state"] == "refused"


@pytest.mark.parametrize(
    "tool, arguments",
    [
        ("request_checkout", {"cart_id": "../approvals"}),
        ("add_to_cart", {"product_id": "../../orders"}),
        ("add_to_cart", {"product_id": "shoe-road", "cart_id": "cart_x/lock"}),
        ("add_to_cart", {"product_id": "shoe-road", "quantity": 0}),
    ],
)
async def test_ids_that_could_change_the_address_are_rejected(world, guard, tool, arguments):  # noqa: F811
    async with Client(await tools(world, guard)) as client:
        await error(client, tool, **arguments)


async def test_the_shops_reason_reaches_the_model(world, guard):  # noqa: F811
    async with Client(await tools(world, guard)) as client:
        assert "product" in (await error(client, "add_to_cart", product_id="nothing")).lower()


@pytest.mark.parametrize("answer", [httpx.Response(500, text="boom"), httpx.Response(503)])
async def test_no_clear_answer_from_checkout_says_to_ask_again(world, guard, answer):  # noqa: F811
    broken = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: answer), base_url="http://guard"
    )
    async with Client(await tools(world, guard, checkout=broken)) as client:
        message = await error(client, "request_checkout", cart_id="cart_" + "0" * 24)
    assert "will not be charged twice" in message and "boom" not in message


async def test_it_starts_over_stdio():
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentpay.agent.mcp_server"],
        env={
            "SHOP_AGENT_KEY": "s" * 24,
            "GUARD_AGENT_KEY": "g" * 24,
            "AGENT_MANDATE_ID": "mnd_" + "0" * 32,
        },
    )
    async with Client(server) as client:
        assert sorted(t.name for t in (await client.list_tools()).tools) == TOOLS


@pytest.mark.parametrize(
    "answer, says",
    [
        (httpx.Response(401, json={"detail": "Missing or wrong key"}), "do not retry"),
        (
            httpx.Response(503, json={"detail": "Busy; nothing was reserved"}),
            "nothing was reserved",
        ),
    ],
)
async def test_checkout_says_when_nothing_happened(world, guard, answer, says):  # noqa: F811
    broken = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: answer), base_url="http://guard"
    )
    async with Client(await tools(world, guard, checkout=broken)) as client:
        message = await error(client, "request_checkout", cart_id="cart_" + "0" * 24)
    assert says in message


async def test_search_asks_for_as_many_as_the_shop_gives(world, guard):  # noqa: F811
    async with world.shop_app.state.sessionmaker() as session:
        session.add_all(
            Product(id=f"Extra_{n}", name="Extra", description="", price_cents=100 + n)
            for n in range(30)
        )
        await session.commit()
    async with Client(await tools(world, guard)) as client:
        assert len(await call(client, "search_products")) == 35
        await call(client, "add_to_cart", product_id="Extra_1")


def test_a_bad_configuration_never_shows_the_keys(monkeypatch):
    monkeypatch.setitem(ToolSettings.model_config, "env_file", None)
    monkeypatch.setenv("SHOP_AGENT_KEY", "short-secret")
    monkeypatch.setenv("GUARD_AGENT_KEY", "guard-secret-0123456789")
    monkeypatch.delenv("AGENT_MANDATE_ID", raising=False)
    with pytest.raises(ValidationError) as failed:
        ToolSettings()
    assert "secret" not in str(failed.value)


def test_only_the_agents_own_variables_move_its_keys(monkeypatch):
    monkeypatch.setitem(ToolSettings.model_config, "env_file", None)
    monkeypatch.setenv("SHOP_AGENT_KEY", "s" * 24)
    monkeypatch.setenv("GUARD_AGENT_KEY", "g" * 24)
    monkeypatch.setenv("AGENT_MANDATE_ID", "mnd_" + "0" * 32)
    monkeypatch.setenv("SHOP_URL", "http://elsewhere.invalid")
    monkeypatch.setenv("GUARD_URL", "http://elsewhere.invalid")
    settings = ToolSettings()
    assert "elsewhere" not in settings.shop_url + settings.guard_url
