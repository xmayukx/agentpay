"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import OrderLines from "@/components/OrderLines";
import { all, Refusal } from "@/lib/client";
import { Entry, Order, timeline } from "@/lib/orders";

export default function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [problem, setProblem] = useState("");

  const load = useCallback(async () => {
    try {
      const found = await all<Order>("/api/guard/orders");
      setEntries(await all<Entry>("/api/guard/audit"));
      setOrders(found);
      setProblem("");
    } catch (error) {
      if (error instanceof Refusal && error.status === 401) window.location.assign("/signin");
      else setProblem((error as Error).message);
    }
  }, []);

  // Payments and the assistant change these while the page is open.
  useEffect(() => {
    load();
    const again = setInterval(load, 4000);
    return () => clearInterval(again);
  }, [load]);

  return (
    <div className="wrap page">
      <h2>Orders</h2>
      <p className="mut">Everything the assistant asked to buy, and what became of it.</p>
      {problem && <p className="problem" role="alert">{problem}</p>}
      {!orders && !problem && <p className="mut">Loading</p>}
      {orders?.length === 0 && <p className="mut">No orders yet. Ask the assistant to buy something.</p>}
      {orders?.map((order) => (
        <div className="box" key={order.cart_id}>
          <OrderLines order={order} />
          {order.state === "approval_needed" && (
            <Link className="btn small gap" href="/approvals">Review it</Link>
          )}
          <ol className="time">
            {timeline(order.cart_id, entries).map((moment) => (
              <li key={moment.seq}>
                {moment.what}
                <div className="mut small-print">
                  {new Date(moment.at).toLocaleString()}, record {moment.hash.slice(0, 12)}
                </div>
              </li>
            ))}
          </ol>
          <p className="mut small-print">Order {order.order_id}</p>
        </div>
      ))}
    </div>
  );
}
