"""Talking to Conduit, the only thing that moves money.

Anything short of a clear answer is `Unknown`: the money may or may not have moved, so the
caller keeps the reservation and asks again. Repeats are safe because every create and
capture carries an idempotency key made from the cart.
"""

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

TAKEN = ("captured", "partially_refunded", "refunded")
NOT_TAKEN = ("failed", "canceled")  # and can never be captured


class Payment(BaseModel):
    model_config = ConfigDict(strict=True)

    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    status: str
    amount: int
    currency: str


class Unknown(Exception):
    pass


class Conduit:
    def __init__(self, client: httpx.AsyncClient, key: str):
        self.client, self.key = client, key

    async def _call(self, method: str, path: str, *, repeat_key: str | None = None, **kwargs):
        headers = {"Authorization": f"Bearer {self.key}"}
        if repeat_key:
            headers["Idempotency-Key"] = repeat_key
        try:
            reply = await self.client.request(method, path, headers=headers, **kwargs)
            if not reply.is_success:
                raise Unknown(f"Conduit answered {reply.status_code}")
            return Payment.model_validate(reply.json())
        except httpx.HTTPError:
            raise Unknown("Conduit did not answer") from None
        except (ValueError, ValidationError):
            raise Unknown("Conduit's answer could not be read") from None

    async def create(
        self, cart_id: str, amount: int, currency: str, description: str, provider: str | None
    ) -> Payment:
        body = {"amount": amount, "currency": currency, "description": description}
        if provider:
            body["provider"] = provider
        return await self._call(
            "POST", "/payments", repeat_key=f"agentpay:{cart_id}:create", json=body
        )

    async def get(self, payment_id: str) -> Payment:
        return await self._call("GET", f"/payments/{payment_id}")

    async def capture(self, cart_id: str, payment_id: str) -> Payment:
        return await self._call(
            "POST", f"/payments/{payment_id}/capture", repeat_key=f"agentpay:{cart_id}:capture"
        )

    async def cancel(self, cart_id: str, payment_id: str) -> Payment:
        return await self._call(
            "POST", f"/payments/{payment_id}/cancel", repeat_key=f"agentpay:{cart_id}:cancel"
        )
