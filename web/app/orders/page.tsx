"use client";

import Link from "next/link";
import { useCallback, useRef, useState } from "react";
import OrderLines from "@/components/OrderLines";
import { all, Refusal } from "@/lib/client";
import { Entry, Order, timeline, unlisted } from "@/lib/orders";
import { usePoll } from "@/lib/poll";

export default function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [problem, setProblem] = useState("");

  // The record only grows, so after the first time only its newest entries are fetched.
  const record = useRef(new Map<number, Entry>());

  const load = useCallback(async () => {
    try {
      const found = await all<Order>("/api/guard/orders", (order) => order.cart_id);
      const newest = Math.max(0, ...record.current.keys());
      const fresh = await all<Entry>("/api/guard/audit", (e) => e.seq, (page) =>
        page.some((e) => e.seq <= newest),
      );
      for (const entry of fresh) record.current.set(entry.seq, entry);
      setEntries([...record.current.values()]);
      setOrders(found);
      setProblem("");
    } catch (error) {
      if (error instanceof Refusal && error.status === 401) window.location.assign("/signin");
      else setProblem((error as Error).message);
    }
  }, []);

  // Payments and the assistant change these while the page is open.
  usePoll(load);

  return (
    <div className="wrap page">
      <h2>Orders</h2>
      <p className="mut">Everything the assistant asked to buy, and what became of it.</p>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {!orders && !problem && <p className="mut">Loading</p>}
      {orders?.length === 0 && unlisted(orders, entries).length === 0 && (
        <p className="mut">No orders yet. Ask the assistant to buy something.</p>
      )}
      {orders?.map((order) => (
        <div className="box" key={order.cart_id}>
          <OrderLines order={order} />
          {order.state === "approval_needed" && (
            <Link className="btn small gap" href="/approvals">Review it</Link>
          )}
          <ol className="time">
            {timeline(order.cart_id, entries).map((moment) => (
              <li key={moment.seq} className={moment.tone}>
                {moment.what}
                {moment.why && <div className="mut small-print">{moment.why}</div>}
                <div className="mut small-print">
                  {new Date(moment.at).toLocaleString()}, record {moment.hash.slice(0, 12)}
                </div>
              </li>
            ))}
          </ol>
          <p className="mut small-print">Order {order.order_id}</p>
        </div>
      ))}
      {orders && unlisted(orders, entries).length > 0 && (
        <>
          <h3>Refused before an order was kept</h3>
          {unlisted(orders, entries).map((entry) => (
            <div className="box" key={entry.seq}>
              <span className="tag no">Refused</span>
              <p>{entry.data.reasons?.join(". ")}</p>
              <p className="mut small-print">
                {new Date(entry.at).toLocaleString()}, record {entry.hash.slice(0, 12)}
              </p>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
