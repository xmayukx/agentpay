"""Scripted agents against the running stack, and what was measured. Started by bench/run.sh.

They do what a model would do through its tools: fill a cart and ask to check out. So the
numbers are AgentPay's and Conduit's own, without the model's thinking time.
"""

import argparse
import json
import platform
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests" / "live"))

from stack import User, agentpay, cart, checkout, conduit, sql, wait_for  # noqa: E402

WASP = 480_000  # $4,800
OUT = Path(__file__).parent / "results.json"


def percentiles(seconds: list[float]) -> dict:
    if len(seconds) < 2:
        return {}
    cuts = statistics.quantiles(seconds, n=100, method="inclusive")
    found = {"p50": cuts[49], "p95": cuts[94], "p99": cuts[98], "max": max(seconds)}
    return {name: round(value * 1000) for name, value in found.items()}  # milliseconds


def buy(mandate: str, product: str) -> tuple[str, str, float]:
    """One purchase: the cart, then the checkout, which alone is timed."""
    cart_id = cart(product)
    started = time.perf_counter()
    state = checkout(mandate, cart_id)["state"]
    return cart_id, state, time.perf_counter() - started


def count(query: str) -> int:
    return int(sql("conduit-db", "conduit", query) or 0)


def captured() -> int:
    return count("select count(*) from payments where status = 'captured'")


def unpaid(carts: list[str]) -> int:
    wanted = ",".join(f"'{c}'" for c in carts)
    query = f"select count(*) from checkouts where cart_id in ({wanted}) and state <> 'paid'"
    return int(sql("guard-db", "guard", query))


def steady(you: User, seconds: int, workers: int) -> dict:
    """A mix for the charts: mostly within the limit, some held, some refused."""
    mandates = [
        you.limit(per_order=1_000_000, total=100_000_000) for _ in range(20)
    ]  # $20,000,000: more than the run can spend
    end = time.monotonic() + seconds
    done: list[tuple[str, str, float]] = []
    too_late: list[str] = []  # held orders whose budget was spent before the yes arrived

    def shopper(number: int):
        chooser = random.Random(number)
        while time.monotonic() < end:
            product = chooser.choices(["wasp", "kestrel", "talon-f1"], [80, 12, 8])[0]
            # Spread the spending, so that no one limit runs out.
            result = buy(mandates[(number + len(done) // 25) % len(mandates)], product)
            done.append(result)
            if result[1] == "approval_needed" and chooser.random() < 0.25:
                if chooser.random() < 0.75:
                    body = you.approval(you.order(result[0]))
                    reply = you.api.post(f"/approvals/{result[0]}", json=body)
                    if reply.status_code == 409:
                        too_late.append(result[0])
                    else:
                        you._ok(reply)
                else:
                    you._ok(you.api.post(f"/approvals/{result[0]}/reject"))
            time.sleep(chooser.uniform(0.5, 2.5))

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(shopper, range(workers)))
    states: dict[str, int] = {}
    for _, state, _ in done:
        states[state] = states.get(state, 0) + 1
    return {
        "seconds": seconds,
        "agents": workers,
        "checkouts": len(done),
        "per_second": round(len(done) / seconds, 1),
        "states": states,
        "approvals_too_late": len(too_late),
        "milliseconds": {
            state: percentiles([t for _, s, t in done if s == state]) for state in states
        },
    }


def flat_out(you: User, seconds: int, workers: int) -> dict:
    """As fast as the agents can go, every order within the limit and paid at once."""
    mandates = [you.limit(per_order=WASP, total=100_000_000) for _ in range(20)]
    end = time.monotonic() + seconds

    def shopper(number: int) -> list[tuple[str, float]]:
        done = []
        while time.monotonic() < end:
            _, state, took = buy(mandates[(number + len(done)) % len(mandates)], "wasp")
            done.append((state, took))
        return done

    with ThreadPoolExecutor(workers) as pool:
        done = [one for some in pool.map(shopper, range(workers)) for one in some]
    paid = [took for state, took in done if state == "paid"]
    return {
        "seconds": seconds,
        "agents": workers,
        "paid": len(paid),
        "not_paid": len(done) - len(paid),
        "paid_per_second": round(len(paid) / seconds, 1),
        "milliseconds": percentiles(paid),
    }


def burst(you: User, asked: int, affordable: int) -> dict:
    """Far more checkouts at once than the budget allows."""
    mandate = you.limit(per_order=WASP, total=affordable * WASP)
    carts = [cart("wasp") for _ in range(asked)]
    before = captured()
    started = time.perf_counter()
    with ThreadPoolExecutor(asked) as pool:
        states = list(pool.map(lambda c: checkout(mandate, c)["state"], carts))
    took = time.perf_counter() - started
    bought = [c for c, s in zip(carts, states, strict=True) if s != "refused"]
    wait_for("the burst's payments", lambda: unpaid(bought) == 0, seconds=600)
    return {
        "at_once": asked,
        "budget_for": affordable,
        "accepted": len(bought),
        "refused": states.count("refused"),
        "charged": captured() - before,
        "all_answered_seconds": round(took, 1),
    }


def repeats(you: User, times: int) -> dict:
    """An agent that keeps asking for the same order."""
    mandate = you.limit(per_order=WASP, total=10 * WASP)
    one = cart("wasp")
    before = captured()
    with ThreadPoolExecutor(times) as pool:
        list(pool.map(lambda _: checkout(mandate, one), range(times)))
    wait_for("the payment", lambda: unpaid([one]) == 0)
    return {"asked": times, "charged": captured() - before}


def outage(you: User, orders: int, seconds: int) -> dict:
    """Conduit stops answering while orders arrive, then comes back."""
    mandate = you.limit(per_order=WASP, total=orders * WASP)
    carts = [cart("wasp") for _ in range(orders)]
    before = captured()
    conduit("pause", "api")
    try:
        with ThreadPoolExecutor(orders) as pool:
            asked = time.perf_counter()
            states = list(pool.map(lambda c: checkout(mandate, c)["state"], carts))
            answered = time.perf_counter() - asked
        time.sleep(seconds)
    finally:
        conduit("unpause", "api")
    back = time.monotonic()
    wait_for("recovery", lambda: unpaid(carts) == 0, seconds=600)
    return {
        "orders": orders,
        "held_while_down": states.count("reserved"),
        "agents_answered_after_seconds": round(answered),
        "down_seconds_at_least": seconds,
        "all_paid_seconds_after_return": round(time.monotonic() - back),
        "charged": captured() - before,
    }


def machine() -> dict:
    return {"date": date.today().isoformat(), "os": platform.system(), "cpu": platform.machine()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=300, help="length of the steady mix")
    parser.add_argument("--agents", type=int, default=8)
    args = parser.parse_args()
    results = {"where": machine()}
    steps = {
        "steady": lambda you: steady(you, args.seconds, args.agents),
        "flat_out": lambda you: flat_out(you, seconds=30, workers=args.agents),
        "burst": lambda you: burst(you, asked=100, affordable=40),
        "repeats": lambda you: repeats(you, times=30),
        "outage": lambda you: outage(you, orders=20, seconds=45),
    }
    for name, step in steps.items():
        print(f"{name}...", flush=True)
        results[name] = step(User())
        print(json.dumps(results[name]), flush=True)
        OUT.write_text(json.dumps(results, indent=2) + "\n")
    audit = agentpay(
        "exec", "-T", "guard", "python", "-m", "agentpay.guard.audit_verify", check=False
    )
    results["audit"] = audit.stdout.strip()
    results["payments_charged_twice"] = count(
        "select count(*) from (select description from payments where status = 'captured' "
        "group by description having count(*) > 1) t"
    )
    OUT.write_text(json.dumps(results, indent=2) + "\n")
    print(results["audit"], "| charged twice:", results["payments_charged_twice"])


if __name__ == "__main__":
    main()
