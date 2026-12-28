"""House rules, held in Open Policy Agent (policy/checkout.rego).

The policy can only refuse. The limits you signed are enforced in code (checkout.py), so a
wrong or altered policy cannot allow more than you signed.
"""

import httpx

from agentpay.guard.shop import Order


class PolicyUnavailable(Exception):
    pass


async def house_rules(client: httpx.AsyncClient, order: Order) -> list[str]:
    """Reasons to refuse. No clear answer means no purchase."""
    try:
        reply = await client.post("/v1/data/agentpay/checkout", json={"input": order.model_dump()})
        reply.raise_for_status()
        deny = reply.json()["result"]["deny"]  # absent if the policy is not loaded
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise PolicyUnavailable from None
    if not isinstance(deny, list) or not all(isinstance(reason, str) for reason in deny):
        raise PolicyUnavailable
    return sorted(deny)
