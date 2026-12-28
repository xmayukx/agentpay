"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { call, Refusal } from "@/lib/client";
import { sign, signingKey } from "@/lib/keys";
import { cents, dollars, mandateId, mandateMessage, SHOP_ID, Terms } from "@/lib/terms";

type Limit = { id: string; status: string; payload: string };
type Key = { id: string; created_at: string; revoked: boolean };

/** Every limit, not only the newest page: an old one may still be spendable. */
async function allLimits(): Promise<Limit[]> {
  const found: Limit[] = [];
  for (;;) {
    const page = await call<Limit[]>(`/api/guard/mandates?limit=100&offset=${found.length}`);
    found.push(...page);
    if (page.length < 100) return found;
  }
}

export default function SpendingLimit() {
  const [userId, setUserId] = useState<string | null>(null);
  const [limits, setLimits] = useState<Limit[]>([]);
  const [keys, setKeys] = useState<Key[]>([]);
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);

  const fail = useCallback((error: unknown) => {
    if (error instanceof Refusal && error.status === 401) window.location.assign("/signin");
    else setProblem((error as Error).message);
  }, []);

  const load = useCallback(async () => {
    try {
      const me = await call<{ id: string }>("/api/guard/me");
      setLimits(await allLimits());
      setKeys((await call<Key[]>("/api/guard/keys")).filter((k) => !k.revoked));
      setUserId(me.id);
    } catch (error) {
      fail(error);
    }
  }, [fail]);

  useEffect(() => {
    load();
  }, [load]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    setProblem("");
    setDone("");
    const perOrder = cents(String(form.get("per_order")));
    const total = cents(String(form.get("total")));
    const days = Number(form.get("days"));
    if (!perOrder || !total) return setProblem("Type each amount in dollars, up to $1,000,000.");
    if (perOrder > total) return setProblem("One order cannot be more than the total.");
    setBusy(true);
    try {
      const key = await signingKey(userId!, String(form.get("password")));
      const terms: Terms = {
        id: mandateId(),
        user_id: userId!,
        key_id: key.keyId,
        shops: [SHOP_ID],
        currency: "USD",
        per_order_cents: perOrder,
        total_cents: total,
        // Five minutes short, so a slow Guard clock does not refuse the longest choice.
        expires_at: Math.floor(Date.now() / 1000) + days * 86400 - 300,
      };
      const payload = JSON.stringify(terms);
      const signature = await sign(key.privateKey, mandateMessage(payload));
      await call("/api/guard/mandates", "POST", { payload, signature });
      (element.elements.namedItem("password") as HTMLInputElement).value = "";
      await load();
      setDone(`Signed: up to ${dollars(perOrder)} an order and ${dollars(total)} in all.`);
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  }

  async function revoke(path: string) {
    setProblem("");
    setDone("");
    try {
      await call(`/api/guard/${path}/revoke`, "POST");
      await load();
    } catch (error) {
      fail(error);
    }
  }

  if (!userId) {
    return (
      <div className="wrap page">
        <h2>Spending limit</h2>
        <p className={problem ? "problem" : "mut"}>{problem || "Loading"}</p>
      </div>
    );
  }

  return (
    <div className="wrap page">
      <h2>Spending limit</h2>
      <p className="mut">
        The assistant cannot go past this. Your browser signs it with a key that never leaves
        this computer.
      </p>
      <form className="box" onSubmit={submit}>
        <div className="two">
          <div>
            <label htmlFor="per_order">Most on one order</label>
            <input id="per_order" name="per_order" defaultValue="$250,000" inputMode="decimal" />
          </div>
          <div>
            <label htmlFor="total">Most in total</label>
            <input id="total" name="total" defaultValue="$1,000,000" inputMode="decimal" />
          </div>
          <div>
            <label htmlFor="store">Store</label>
            <input id="store" value="Caliburn" disabled />
          </div>
          <div>
            <label htmlFor="days">Lasts for</label>
            <select id="days" name="days" defaultValue="7">
              <option value="1">1 day</option>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90">90 days</option>
            </select>
          </div>
        </div>
        <label htmlFor="password">Password, needed once to register this browser’s key</label>
        <input id="password" name="password" type="password" autoComplete="current-password" />
        {problem && <p className="problem" role="alert">{problem}</p>}
        {done && <p className="ok" role="status">{done}</p>}
        <button className="btn gap" disabled={busy}>Sign limit</button>
      </form>

      <h3>Your limits</h3>
      {limits.length === 0 && <p className="mut">None yet. Sign one above.</p>}
      {limits.map((limit) => {
        const terms = JSON.parse(limit.payload) as Terms;
        return (
          <div className="box" key={limit.id}>
            <div className="spread">
              <b>
                {dollars(terms.per_order_cents)} an order, {dollars(terms.total_cents)} in all
              </b>
              <span className={`tag ${limit.status === "active" ? "ok" : "no"}`}>{limit.status}</span>
            </div>
            <p className="mut">Until {new Date(terms.expires_at * 1000).toLocaleString()}</p>
            <details>
              <summary className="mut">Exactly what you signed</summary>
              <pre>{JSON.stringify(terms, null, 2)}</pre>
            </details>
            {limit.status === "active" && (
              <button className="btn line small gap" onClick={() => revoke(`mandates/${limit.id}`)}>
                Cancel this limit
              </button>
            )}
          </div>
        );
      })}

      <h3>Signing keys</h3>
      <p className="mut">
        Each browser you sign from has its own key, five at most. Removing a key also stops every
        limit it signed.
      </p>
      {keys.map((key) => (
        <div className="box spread" key={key.id}>
          <span>Added {new Date(key.created_at).toLocaleString()}</span>
          <button className="btn line small" onClick={() => revoke(`keys/${key.id}`)}>
            Remove key
          </button>
        </div>
      ))}
    </div>
  );
}
