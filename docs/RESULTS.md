# Measured results

Local test load on one laptop (Apple M3, 8 cores; Docker given 8 GB), with tracing on, Conduit's pretend payment provider and no model in the loop: scripted agents fill carts and ask to check out, as a model would through its tools. These are not production numbers, and they include no network distance or real payment provider.

Run of 29 December 2026. The raw figures are in [bench/results.json](../bench/results.json); `./bench/run.sh` repeats the test (stop the demo first), then `./bench/run.sh down`.

## A steady mix, 5 minutes, 8 agents

1,519 checkouts, about 5 a second: 1,117 paid at once, 161 held for approval, 241 refused (a banned product, or the budget was used up).

| Checkout answered | p50 | p95 | p99 |
| --- | --- | --- | --- |
| Paid | 61 ms | 94 ms | 131 ms |
| Held for approval | 25 ms | 41 ms | 57 ms |
| Refused | 25 ms | 42 ms | 62 ms |

## As fast as 8 agents can go, 30 seconds

39 paid orders a second (47 in an earlier run), p50 174 ms, p95 227 ms, none left unpaid.

## Under attack and failure

| Test | Result |
| --- | --- |
| 100 checkouts at once on a budget for 40 | 40 accepted and charged, 60 refused |
| The same order asked for 30 times at once | charged once |
| Conduit stops answering while 20 orders arrive | all 20 held; each agent heard "reserved" within 30 s; all paid 11 s after Conduit returned; 20 charges |
| Payments charged twice, over the whole run | 0 |
| Audit log after the run | intact |

## Pictures from the run

The Grafana dashboard. The hump is the flat-out test, and the spike in unfinished payments is the outage.

![Grafana dashboard](img/grafana.png)

One checkout in Jaeger, from the Guard through the shop into Conduit:

![A checkout trace](img/jaeger-checkout.png)

One chat message in Jaeger, including the model's calls:

![A chat trace](img/jaeger-chat.png)
