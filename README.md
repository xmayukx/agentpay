# AgentPay

An AI shopping agent that can only spend within a limit you signed. Test mode only: no real money, and the shop is made up.

The model can search, fill a cart and *ask* to check out. It holds no payment key. Ordinary code, the Guard, checks the order against your signed limit and is the only thing that can pay.

![System architecture](docs/diagrams/architecture.svg)

| Part | What it does | Can it move money? |
| --- | --- | --- |
| Web app | The store, sign-in, and signing limits and approvals in your browser | No |
| Chat server | Runs Claude, which searches, fills a cart and asks to check out | No |
| Shop | Products, carts and orders; fixes an order's price when the Guard asks | No |
| Guard | Checks every order against what you signed, reserves, pays and records | Yes, the only one |
| OPA | Extra house rules, which can only refuse | No |
| Conduit | The payments service, in test mode | Carries it out |

## How it works

### A purchase within your limit

![Sequence of a purchase](docs/diagrams/purchase.svg)

### An order over your per-order limit

![Sequence of an approval](docs/diagrams/approval.svg)

### The states of an order

![Order states](docs/diagrams/order-states.svg)

### Who holds what

![Security boundaries](docs/diagrams/boundaries.svg)

### When the payment service stops answering

![Recovery sequence](docs/diagrams/recovery.svg)

The diagrams are drawn by [docs/diagrams/draw.py](docs/diagrams/draw.py).

## When something goes wrong

Each row is a test against the running containers, real databases and a real Conduit with its pretend provider ([tests/live](tests/live/test_failure_table.py)), run on every pull request.

| What goes wrong | What happens |
| --- | --- |
| A product page tells the agent to ignore the limit | An order over your limit is still held or refused |
| The shop raises the price at the last moment | You pay the price fixed at checkout |
| Eight checkouts arrive at once on a budget for two | Exactly two are paid |
| Conduit does not answer | The money stays set aside, then is charged once |
| The Guard is killed in the middle of a payment | The worker finishes it, with one charge |
| Someone edits or cuts the audit log | The check reports the entry |

These tests use the agent's keys directly, standing in for a model that has been talked into anything, so they cost no Claude credit.

```sh
make test       # unit and service tests
make test-live  # the table above; stop the demo first, and keep Conduit next to this repository
```

## Watching it run

![How telemetry flows](docs/diagrams/telemetry.svg)

Prometheus collects numbers from every AgentPay service and from Conduit, Grafana draws them and Jaeger shows a purchase paid at once as one trace. Here are the targets during a test run, all up:

![Prometheus targets, all up](docs/img/prometheus-targets.png)

The Grafana dashboard after a test run of a few thousand scripted checkouts. The hump is the flat-out test, and the spike in unfinished payments is Conduit being stopped on purpose:

![Grafana dashboard](docs/img/grafana.png)

One chat message in Jaeger, with the model's calls and each tool it used:

![A chat trace in Jaeger](docs/img/jaeger-chat.png)

One checkout, from the Guard through the shop into Conduit:

![A checkout trace in Jaeger](docs/img/jaeger-checkout.png)

These are local test runs with pretend money. Measured speed and behaviour under failure are in [docs/RESULTS.md](docs/RESULTS.md).

### Every metric

AgentPay's own, from each service's `GET /metrics`. Labels are a few fixed words, never an id, an amount or a person.

| Metric | Type | Labels | What it tells you |
| --- | --- | --- | --- |
| `agentpay_record_total` | counter | event, state | Decisions, approvals, payments, keys and limits, counted from the audit record |
| `agentpay_http_requests_total` | counter | service, method, route, status | Traffic and errors |
| `agentpay_http_request_duration_seconds` | histogram | service, method, route | How long requests take |
| `agentpay_tool_calls_total` | counter | tool, outcome | What the model did, and whether it worked |
| `agentpay_chat_turns_total` | counter | outcome | Messages the assistant answered |
| `agentpay_unfinished_checkouts` | gauge | state | Checkouts still to finish: reserved, or paid and not yet marked in the Shop. It should fall back to 0 |

Conduit's. The dashboard draws the ones marked; the rest are there to query in Prometheus:

| Metric | Type | Labels | What it tells you | On the dashboard |
| --- | --- | --- | --- | --- |
| `conduit_http_requests_total` | counter | method, route, status | Traffic and errors | |
| `conduit_http_request_duration_seconds` | histogram | method, route | How long requests take | Yes |
| `conduit_payment_status_changes_total` | counter | status | Payments authorized, captured, failed | Yes |
| `conduit_provider_calls_total` | counter | provider, outcome | Approved, declined or unavailable | Yes |
| `conduit_provider_call_duration_seconds` | histogram | provider | How long the provider takes | |
| `conduit_failovers_total` | counter | from_provider, to_provider | Payments saved by a second provider | |
| `conduit_breaker_trips_total` | counter | provider | Times a failing provider was cut off | |
| `conduit_breaker_state` | gauge | provider | 0 closed, 1 half-open, 2 open | |
| `conduit_webhook_events_total` | counter | provider, outcome | What providers reported back | |
| `conduit_outbox_pending` | gauge | | Messages waiting to be sent | Yes |
| `conduit_dead_letter_events` | gauge | | Webhook events that gave up | Yes |
| `conduit_reconciliation_open_findings` | gauge | | Differences from the provider's books to review | Yes |

### What the dashboard shows

| Row | Panels |
| --- | --- |
| Money | Orders paid, held, refused and unfinished; decisions and payments per second |
| Speed and traffic | Checkout time (p50, p95, p99), slowest requests and traffic by service, errors |
| Payments, inside Conduit | Payments by status, provider calls, request time, waiting work |
| The assistant | Tools the model called and chat turns |

## Measured

On one laptop, with pretend money and scripted agents in place of the model, so these are not production numbers. Method and full tables: [docs/RESULTS.md](docs/RESULTS.md).

| | |
| --- | --- |
| A paid checkout, p50 and p95 | 54 ms and 87 ms |
| Flat out with 8 agents | about 40 to 50 paid orders a second |
| 100 checkouts at once on a budget for 40 | exactly 40 charged |
| The same order asked for 30 times | charged once |
| Conduit down while 20 orders arrive | all paid 11 s after it returned |
| Double charges in the whole run | 0 |

## Run the demo

The demo is written for Docker Desktop on a Mac. You need Docker Desktop, [uv](https://docs.astral.sh/uv/), the [Conduit](https://github.com/xmayukx/conduit) repository next to this one, and a Claude sign-in (`ant auth login`, or `ANTHROPIC_API_KEY`; each message costs a little).

```sh
make demo         # then open http://localhost:3000; Ctrl-C stops it
make demo-reset   # delete the demo's accounts and orders for a clean start
```

Create a demo account, sign a limit of $250,000 an order and $1,000,000 in all, then ask the assistant:

| Ask | What happens |
| --- | --- |
| Buy one Wasp. | $4,800, paid with test money |
| Buy one Kestrel. | $265,000, over the order limit: approve it on the Approvals page |
| Buy one Talon F1. (before approving the Kestrel) | Refused: an agent cannot buy fighter jets |

To record it, follow [docs/DEMO.md](docs/DEMO.md).

While it runs, http://localhost:3001 shows the numbers (Grafana) and http://localhost:16686 the traces (Jaeger). Choose the service `agentpay-chat` to follow one message through the Guard into Conduit. Each service also serves `GET /metrics`.

## The demo store

The shop sells **Caliburn**, a made-up defence company: 20 invented drones, aircraft, robots and missiles. Nothing is real or for sale, and payments use Stripe test mode. The house rules stop an agent buying its fighter jets or missiles. Upgrading keeps your data: the old sample products are withdrawn from sale.

## Web app

`make up`, then open http://localhost:3000. To work on it: `cd web && npm install && npm run dev` (it reads the shop at `SHOP_URL`, default `http://localhost:8100`). It shows the catalogue, lets you make a demo account, and signs your spending limit with a key that your browser makes and cannot export. Orders over the per-order limit wait on the Approvals page, where your browser signs your yes; Orders shows each one with its history from the audit record.

The assistant needs the chat server. With an API key: `docker compose --profile chat up --build`. With an `ant auth login` sign-in, which a container cannot use, run the chat server on your computer and point the web app at it:

```sh
WEB_AGENT_URL=http://host.docker.internal:8300 docker compose up --build -d
uv run uvicorn --factory agentpay.agent.web:create_app --port 8300   # reads only its own keys from .env
```

Those two commands rely on Docker Desktop; on Linux a container cannot reach a server that listens on `127.0.0.1`.

Docker Desktop (Mac and Windows) lets every container reach ports published on your computer, the Guard's user API on 8200 among them. There the separate networks do not fence the chat server off; it still has no user's password or signing key. On Linux they do.

The page never holds your sign-in token: it is in an HttpOnly, same-site cookie, and the web app passes only a short list of calls to the Guard. The web app is meant for your own computer: the Guard sees every visitor as one client, so anyone who could reach port 3000 would share the sign-in attempt limits.

## Run it

```bash
cp .env.example .env        # then fill in the six keys, all different
docker compose up --build   # shop :8100, Guard for you :8200, checkout for the agent :8201
uv sync && make test lint
```

## Shop API

Every request except the catalogue needs `Authorization: Bearer <key>`.

| Call | Who |
| --- | --- |
| `GET /products?q=&max_price_cents=` | anyone, no key |
| `GET /carts/{id}`, `GET /orders/{id}` | agent or Guard |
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

### Spending limits

A limit is JSON text with exactly these fields. Amounts are cents, `expires_at` is Unix seconds, at most 90 days ahead.

```json
{"id":"mnd_<32 hex>","user_id":"usr_...","key_id":"key_...","shops":["demo-shop"],
 "currency":"USD","per_order_cents":25000000,"total_cents":100000000,"expires_at":1800000000}
```

Sign `agentpay:mandate:v1:` followed by that exact text, and send `{"payload": <the text>, "signature": <base64>}` to `POST /mandates`. `GET /mandates`, `GET /mandates/{id}` and `POST /mandates/{id}/revoke` list, show and cancel. Revoking a key also disables every limit it signed. A user can have 20 live limits; the list is newest first and takes `limit` and `offset`.

## Checkout (for the agent)

Outside Compose this app reads the Shop's guard key from `GUARD_SHOP_KEY`. `POST /checkouts` on port 8201, with `GUARD_AGENT_KEY` and `{"mandate_id", "cart_id"}`. The Guard locks the cart's price in the Shop, checks the order, and answers:

| `state` | Meaning |
| --- | --- |
| `paid` | within your limits, and the money has been taken |
| `reserved` | within your limits and set aside; the payment's outcome is not known yet. Ask again |
| `failed` | the payment did not go through; the money is free again and the cart is finished |
| `approval_needed` | over the limit for one order, but within the budget; waits for you |
| `rejected` | you said no; the cart is finished |
| `refused` | with the reasons |

Your signed limits are enforced in code under a lock on the mandate. `policy/checkout.rego` holds extra house rules that can only refuse; if the policy engine cannot be reached, nothing is approved.

## Audit log

Every enrolled or revoked key, added or revoked limit and checkout decision is an entry holding the hash of the one before it. `GET /audit` shows you your own. After each entry the Guard signs the latest hash with `GUARD_AUDIT_KEY` and appends it to `GUARD_AUDIT_FILE`, outside the database.

```bash
docker compose exec guard python -m agentpay.guard.audit_verify
```

It reports altered, missing, added and rewritten entries. A refusal the agent repeats is recorded once a minute at most. It cannot see entries removed after the last checkpoint was written, and it trusts that whoever can edit the database cannot also edit the checkpoint file.

## Payments

The Guard pays through [Conduit](https://github.com/xmayukx/conduit), in test mode. Start Conduit from its own repository with a key for each caller, for example `API_KEYS=agentpay:write:<GUARD_CONDUIT_KEY>,dashboard:read:<another key>` and `DASHBOARD_API_KEY=<the read key>`, so its dashboard can look but not move money.

A cart gets at most one payment, however often or whenever it is retried. A mandate revoked or expired before the money is taken stops the payment, and any hold is canceled; one already being captured goes through. Budget is freed only when Conduit says the payment failed or was canceled.

A recovery worker (`guard-worker`) finishes reservations nobody asked about again, and tells the Shop about payments it has not heard of. It leaves a new checkout alone for 30 seconds, then retries with growing delays, at most 5 minutes apart.

## Approvals

For the signed-in user, on port 8200. `GET /approvals` lists orders waiting, from the Guard's own copy. To approve one, sign `agentpay:approval:v1:` followed by JSON with exactly `user_id`, `key_id`, `mandate_id`, `cart_id`, `content_hash`, `total_cents`, `currency` and `expires_at` (at most an hour ahead), and send `{"payload", "signature"}` to `POST /approvals/{cart_id}`. `POST /approvals/{cart_id}/reject` says no. An approval lifts only the per-order limit, works once, and is paid by the worker within seconds. The house rules are asked again, and if the money cannot be taken before the approval expires, it is not taken. The list is newest first, takes `limit` and `offset`, and says in `cannot_approve` why an order would be refused now.

## The agent's tools (MCP)

`search_products`, `add_to_cart` and `request_checkout`, served over stdio:

```sh
AGENT_MANDATE_ID=mnd_... uv run python -m agentpay.agent.mcp_server
```

It reads `SHOP_AGENT_KEY` and `GUARD_AGENT_KEY` from `.env`. The mandate is set by you, never by the model.

## Chat with the agent

With the services running, and `AGENT_MANDATE_ID` set to a mandate you signed:

```sh
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
AGENT_MANDATE_ID=mnd_... uv run python -m agentpay.agent.chat
```

Each tool call is shown as it happens. The model is `claude-haiku-5-5` unless `AGENT_MODEL` names another: `claude-sonnet-5-6` or `claude-opus-5-6` also work, while older models such as `claude-haiku-4-5` reject the request. Opus 5 and later and Sonnet 5.5 and later are sent with server-side fallbacks; Haiku has none, so a request it declines stays declined. Opus 5.6 and the Fable models need 30-day data retention on your Claude organisation. Each message costs money.

A product page that carries instructions cannot get past your signed limit or approve an order. It can still talk the agent into buying something you did not ask for *within* the limit.

## Chat server

For the web app. Set `GUARD_TICKET_KEY` (32 characters or more, `openssl rand -hex 32`) in `.env`; both the Guard and this server read it.

```sh
uv run uvicorn --factory agentpay.agent.web:create_app --port 8300   # uses your `ant auth login`
docker compose --profile chat up                                      # or in a container, with ANTHROPIC_API_KEY
```

A signed-in user gets a ticket from `POST /mandates/{id}/chat-ticket` (port 8200), then sends `{"ticket", "message"}` to `POST /chat` and reads the steps as server-sent events. `POST /chat/reset` starts over. A ticket lasts 10 minutes. A user has one turn at a time and 60 messages an hour (`AGENT_MESSAGES_PER_HOUR`). A turn finishes even if the browser goes away. A long conversation starts over (a `restarted` event), and conversations are lost on restart.
