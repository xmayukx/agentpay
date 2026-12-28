/** The user's orders as the Guard has them, and what happened to each. */
import { dollars } from "./terms.ts";

export type Order = {
  cart_id: string;
  order_id: string;
  mandate_id: string;
  state: string;
  reasons: string[];
  lines: { product_id: string; name: string; quantity: number; unit_price_cents: number }[];
  total_cents: number;
  currency: string;
  content_hash: string;
  updated_at: string;
  cannot_approve?: string | null;
};

export type Entry = {
  seq: number;
  at: string;
  event: string;
  hash: string;
  data: { cart_id?: string; state?: string; reasons?: string[] };
};

export const STATE: Record<string, [string, "ok" | "wait" | "no"]> = {
  paid: ["Paid (test money)", "ok"],
  reserved: ["Payment going through", "wait"],
  approval_needed: ["Needs your approval", "wait"],
  refused: ["Refused", "no"],
  rejected: ["Rejected by you", "no"],
  failed: ["Payment failed", "no"],
};

const DECIDED: Record<string, string> = {
  reserved: "The Guard allowed it",
  paid: "The Guard allowed it",
  approval_needed: "The Guard held it for your approval",
  refused: "The Guard refused it",
};

const EVENTS: Record<string, string> = {
  "approval.given": "You approved it, signed in your browser",
  "approval.rejected": "You rejected it",
  "payment.captured": "Paid with test money",
  "payment.failed": "The payment failed",
};

export type Moment = { seq: number; at: string; what: string; why: string; hash: string };

/** One order's story, oldest first, from the Guard's tamper-evident record. */
export function timeline(cartId: string, entries: Entry[]): Moment[] {
  return entries
    .filter((e) => e.data.cart_id === cartId)
    .sort((a, b) => a.seq - b.seq)
    .map((e) => ({
      seq: e.seq,
      at: e.at,
      what:
        e.event === "checkout.decided"
          ? (DECIDED[e.data.state ?? ""] ?? "The Guard decided")
          : (EVENTS[e.event] ?? e.event),
      why: (e.data.reasons ?? []).join(". "),
      hash: e.hash,
    }));
}

export const summary = (order: Order) =>
  order.lines.map((l) => `${l.quantity} × ${l.name} at ${dollars(l.unit_price_cents)}`).join(", ");

export const approvalMessage = (payload: string) => `agentpay:approval:v1:${payload}`;
