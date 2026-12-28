"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import OrderLines from "@/components/OrderLines";
import { all, call, Refusal } from "@/lib/client";
import { sign, signingKey } from "@/lib/keys";
import { approvalMessage, Order } from "@/lib/orders";
import { usePoll } from "@/lib/poll";

export default function Approvals() {
  const [userId, setUserId] = useState("");
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [password, setPassword] = useState("");
  const [problem, setProblem] = useState("");
  const [done, setDone] = useState("");
  const [loadProblem, setLoadProblem] = useState("");
  const latest = useRef(0);
  const [busy, setBusy] = useState(false);

  const fail = useCallback((error: unknown) => {
    if (error instanceof Refusal && error.status === 401) window.location.assign("/signin");
    else setProblem((error as Error).message);
  }, []);

  const load = useCallback(async () => {
    const mine = ++latest.current;
    try {
      const me = await call<{ id: string }>("/api/guard/me");
      const found = await all<Order>("/api/guard/approvals", (order) => order.cart_id);
      if (mine !== latest.current) return; // an answer since then has made this old
      setUserId(me.id);
      setOrders(found);
      setLoadProblem("");
    } catch (error) {
      if (error instanceof Refusal && error.status === 401) window.location.assign("/signin");
      else setLoadProblem((error as Error).message);
    }
  }, []);

  // The assistant can add an order here while the page is open.
  usePoll(load);

  async function answer(order: Order, yes: boolean) {
    setBusy(true);
    setProblem("");
    setDone("");
    try {
      if (yes) {
        const key = await signingKey(userId, password);
        // Exactly the order shown here, from the Guard's own copy, for ten minutes.
        const payload = JSON.stringify({
          user_id: userId,
          key_id: key.keyId,
          mandate_id: order.mandate_id,
          cart_id: order.cart_id,
          content_hash: order.content_hash,
          total_cents: order.total_cents,
          currency: order.currency,
          expires_at: Math.floor(Date.now() / 1000) + 600,
        });
        const signature = await sign(key.privateKey, approvalMessage(payload));
        await call(`/api/guard/approvals/${order.cart_id}`, "POST", { payload, signature });
        setPassword("");
      } else {
        await call(`/api/guard/approvals/${order.cart_id}/reject`, "POST");
      }
      await load();
      setDone(yes ? "Approved. The payment is going through." : "Rejected. Nothing will be charged.");
    } catch (error) {
      fail(error);
      await load(); // the order may have been answered elsewhere, or can no longer be approved
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="wrap page">
      <h2>Approvals</h2>
      <p className="mut">
        Orders over your limit for one order wait here. Only you can approve them, and your
        approval is signed for exactly what you see.
      </p>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {loadProblem && <p className="problem" role="alert">{loadProblem}</p>}
      {done && (
        <p className="ok" role="status">
          {done} <Link href="/orders"><u>See your orders</u></Link>
        </p>
      )}
      {!orders && !loadProblem && <p className="mut">Loading</p>}
      {orders?.length === 0 && <p className="mut">Nothing is waiting for you.</p>}
      {orders?.map((order) => (
        <div className="box" key={order.cart_id}>
          <OrderLines order={order} />
          {order.cannot_approve && <p className="problem">{order.cannot_approve}</p>}
          <button className="btn small gap" disabled={busy || !!order.cannot_approve}
            onClick={() => answer(order, true)}>
            Approve
          </button>{" "}
          <button className="btn line small" disabled={busy} onClick={() => answer(order, false)}>
            Reject
          </button>
        </div>
      ))}
      {!!orders?.length && (
        <>
          <label htmlFor="password">Password, only if this browser has not signed before</label>
          <input id="password" type="password" autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} />
        </>
      )}
    </div>
  );
}
