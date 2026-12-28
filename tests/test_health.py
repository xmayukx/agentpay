import httpx
from conftest import settings

from agentpay.shop.main import create_app


async def test_the_shop_answers_its_health_check():
    transport = httpx.ASGITransport(app=create_app(settings()))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/healthz")).json() == {"status": "ok"}
