# AgentPay

An AI shopping agent that can only spend within a limit you signed. Test mode only.

See [docs/PLAN.md](docs/PLAN.md).

## Run it

```bash
cp .env.example .env        # then fill in the two keys
docker compose up --build   # shop on http://localhost:8100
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
