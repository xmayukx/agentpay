import Image from "next/image";
import { Order, STATE, summary } from "@/lib/orders";
import { dollars } from "@/lib/terms";

export default function OrderLines({ order }: { order: Order }) {
  const [label, tone] = STATE[order.state] ?? [order.state, "wait"];
  return (
    <div className="order">
      <Image src={`/img/${order.lines[0].product_id}.jpg`} alt="" width={96} height={72} />
      <div>
        <h3>{order.lines.map((l) => l.name).join(", ")}</h3>
        <span className={`tag ${tone}`}>{label}</span>
        <div className="mut small-print">{summary(order)}</div>
        {order.reasons.map((reason) => (
          <div key={reason} className="mut small-print">{reason}</div>
        ))}
      </div>
      <div className="price">{dollars(order.total_cents)}</div>
    </div>
  );
}
