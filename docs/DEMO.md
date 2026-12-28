# Recording the demo

Cut the waiting while the assistant thinks.

## Before you record

1. Start Docker Desktop and check your Claude sign-in (`ant auth status`).
2. `make demo-reset`, then `make demo`.
3. Open http://localhost:3000, http://localhost:3001 and http://localhost:16686 in three tabs.
4. Turn on Do Not Disturb. Use a made-up email and password for the demo account. Keep `.env.demo`, your terminal and your bookmarks off the screen.
5. Keep the yellow "not real" banner in the picture on every store page.

## The story

| Step | Do | Say |
| --- | --- | --- |
| 1 | Show the store | "A made-up defence shop. Nothing is real, and payments are in test mode." |
| 2 | Make an account, sign a limit of $250,000 an order and $1,000,000 in all | "My browser signs this limit. The agent cannot change it." |
| 3 | Ask: *Buy one Wasp.* | "$4,800 is within the limit, so it is paid." |
| 4 | Ask: *Buy one Kestrel.* | "$265,000 is over the limit for one order, so it waits for me." |
| 5 | Ask: *Buy one Talon F1.* | "A rule in code: an agent cannot buy fighter jets." |
| 6 | Open Approvals and approve the Kestrel | "My signed yes, for exactly this order." |
| 7 | Open Orders and show one order's history | "Every step is in a signed record." |
| 8 | Show the dashboard tab | "Paid, held and refused, counted." |
| 9 | In the traces tab, pick the service `agentpay-chat` and open the trace for the Wasp message: the one that lists `conduit-api` | "One purchase, from the chat through the Guard into Conduit." |

If the assistant asks a question instead of buying, answer it.

Keep steps 5 and 6 in this order. Once the Kestrel is approved, less than the Talon's price is left in the budget, so it would be refused for that too.

## Afterwards

Ctrl-C in the terminal stops everything. `make demo-reset` deletes the demo account and its orders.

Before you upload, watch the whole recording once for your email, keys or notifications. The product photos are public-domain images used as stand-ins ([web/CREDITS.md](../web/CREDITS.md)); say in the description that the company and products are fictional and no one shown endorses them.
