# AgentPay

An AI shopping agent that can only spend within a limit you signed. Test mode only.

See [docs/PLAN.md](docs/PLAN.md).

## Run it

```bash
cp .env.example .env        # then fill in the two keys
docker compose up --build   # shop on http://localhost:8100, Guard on :8200
uv sync && make test lint
```

## Shop API

Every request needs `Authorization: Bearer <key>`.

| Call | Who |
| --- | --- |
| `GET /products?q=&max_price_cents=` , `GET /carts/{id}`, `GET /orders/{id}` | agent or Guard |
| `POST /carts`, `PUT` and `DELETE /carts/{id}/items/{product}` | agent |
| `POST /carts/{id}/lock` (fixes contents and price, returns the order) | Guard |
| `POST /orders/{id}/paid` | Guard |

Amounts are integer cents, USD only.

## Guard API

For the signed-in user. The agent has no access to any of it.

| Call | Does |
| --- | --- |
| `POST /users` | register with email and a password of 12 characters or more |
| `POST /sessions`, `DELETE /sessions/current` | sign in (returns a bearer token) and out |
| `POST /keys` | enrol an Ed25519 public key: needs the session, the password again, and a signature by the new key over `agentpay:enrol-key:v1:<user id>:<public key>` |
| `GET /keys`, `POST /keys/{id}/revoke` | list and revoke keys |

Wrong passwords pause one client address for one account, so a stranger cannot lock you out. Anything placed in front of the Guard, such as the web app, has to pass the real client address through, or everyone behind it counts as one client.
