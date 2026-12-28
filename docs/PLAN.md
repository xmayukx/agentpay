# AgentPay build plan

An AI agent shops for you. It can only *ask* to check out. The Guard, which is ordinary
code, checks the request against a spending limit you signed, and it alone can call
[Conduit](https://github.com/xmayukx/conduit) to pay. Test mode only.

The source design is the "AgentPay system design" page. This plan follows it and adds the
pieces it leaves open.

## The loop

Every unit of work goes through the same steps:

1. Branch from `main`, build one thing with its tests.
2. Open PR **A**.
3. Review PR A by reading the diff with fresh eyes: money safety first, then correctness,
   then tests. Write the findings on the PR.
4. If there are findings, open PR **B** (fixes, based on A's branch). Review it, and merge it
   into A.
5. When the checks are green on A, merge A into `main`.
6. Update the status table below and start the next unit.

A unit does not merge with a failing check or an open finding. If the same finding survives
two fix rounds, the loop stops and asks the owner.

## Phases

| Phase | Units (one loop each) | Done when |
| --- | --- | --- |
| 0. Conduit is safe to depend on | a) a capture timeout never marks a payment failed; b) an API key per caller, with idempotency keys kept separate per caller; c) provider calls run outside the database transaction | Conduit's tests pass on Postgres, and a silent provider no longer holds database connections |
| 1. Skeleton and shop | a) repo layout, CI, Docker Compose; b) Shop API: products, carts, price lock at checkout, orders | A cart can be built and locked over HTTP |
| 2. Guard decides | a) accounts and signing-key enrolment; b) mandate format and Ed25519 verification; c) checks, OPA policy, budget reservation under a row lock; d) hash-chained audit log | 50 parallel checkouts never overspend a budget; every refusal states its reason |
| 3. Guard pays | a) create and capture through Conduit with fixed idempotency keys; b) recovery worker for stuck reservations; c) approvals for orders over the limit | Killing the Guard at any step ends in one charge or none, never two |
| 4. The agent | a) MCP server: search, add to cart, request checkout; b) agent tool-call loop with live steps | A prompt-injected product page cannot make a payment |
| 5. Web app | a) chat and live steps; b) browser-side signing; c) approval screen and decision timeline | A $4,800 drone purchase works end to end in a browser |
| 6. Prove it | a) traces and metrics; b) attack and fault tests; c) README and demo | Every row of the design's failure table has a passing test |

## Gaps in the design, and the default this plan takes

| # | Gap | Default |
| --- | --- | --- |
| 1 | A signature proves the holder of a key signed, not that the key is yours. A fooled agent could enrol its own key and sign its own limit. | Keys are enrolled only through a signed-in user session. The agent's network cannot reach enrolment or approval endpoints. |
| 2 | An approval is not tied to what was approved. | It signs the cart hash, total, mandate id and an expiry, and works once. The approval screen shows the Guard's copy of the cart, never the agent's text. |
| 3 | Nothing says who may mark an order paid. | The Shop accepts it only from the Guard, with its own credential. |
| 4 | Nothing says when reserved budget is freed. | Released on a definite failure. Held while the outcome is unknown. A refund does not restore budget. |
| 5 | No way to cancel a limit you signed. | Mandates can be revoked; the Guard checks at reservation time and again before capturing. |
| 6 | A hash chain alone does not show a cut-off tail or a full rewrite. | The Guard signs the latest hash, and a copy is kept outside its database. |
| 7 | A Razorpay payment needs a person at a checkout page. | The agent pays in USD only: Stripe sandbox, then the mock. |
| 8 | "Only the Guard can create, capture or refund", but Conduit's dashboard has capture and refund buttons. | Keys carry a scope. In AgentPay the dashboard gets a read-only key. |
| 9 | A prompt-injected page cannot exceed the signed limits, but it can steer the agent into buying something you did not ask for that fits inside them. | Accepted for now: the limits cap the loss, and the web app will show every step. Asking you before every purchase would close it. |

## Needed from the owner

- Phase 4: an LLM API key for the agent service.
- Phase 3: the Stripe test key already in Conduit's `.env` is enough.

## Status

| Unit | State |
| --- | --- |
| 0a capture timeout | merged: conduit #1, #2 |
| 0b API key per caller | merged: conduit #3, #4 |
| 0c provider calls outside the transaction | merged for create, capture and cancel: conduit #5, #6 |
| 1a project setup | merged: agentpay #1, #2 |
| 1b shop | merged: agentpay #3, #4 |
| 2a accounts and keys | merged: agentpay #5, #6 |
| 2b signed limits | merged: agentpay #7, #8 |
| 2c checks and budget | merged: agentpay #9, #10 |
| 2d audit log | merged: agentpay #11, #12 |
| 3a create and capture | merged: agentpay #13, #14 |
| 3b recovery worker | merged: agentpay #15, #16 |
| 3c approvals | merged: agentpay #17, #18 |
| 4a MCP server | merged: agentpay #19, #20 |
| 4b agent loop | merged: agentpay #21, #23 (#22 closed unmerged); live run on claude-haiku-5-5 passed |
| 5a chat server | merged: agentpay #27, #28 |
| Caliburn catalogue | merged: agentpay #29, #30 |
| Web store front | merged: agentpay #31, #32 |
| 5b sign-in and signing | merged: agentpay #33, #34 |
| 5 assistant panel | merged: agentpay #35, #36 |
| 5c approvals and orders | merged: agentpay #37, #38 |
| 5 demo command | merged: agentpay #39, #40; phase 5 complete |
| 6a traces and metrics | merged: agentpay #41, #42 |
| 6b failure tests | merged: agentpay #43, #44 |
| 6c README and demo write-up | merged: agentpay #45, #46 |

## Follow-ups left from Phase 0

- Conduit: record each refund as its own row, then move the refund call outside the transaction.
  A provider's refunded total alone cannot say which refund it includes.
- Conduit: settle a crashed authorization that is never retried (it stays `created`).
- Conduit: a Razorpay refund has no idempotency key, so a repeat after a lost reply can refund twice.
- Conduit: the fault benchmarks have not been re-run since 0c.

## Showing the project

| Phase | Status |
| --- | --- |
| 1 theme | approved |
| 2 measurements and dashboards | merged: agentpay #47, #48 |
| 3 README with diagrams | merged: agentpay #50, #51 |
| 4 social slides | not started |
| 5 demo video | not started |
