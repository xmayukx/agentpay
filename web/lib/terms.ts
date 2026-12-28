/** The text a spending limit is signed as. The Guard reads it strictly, field for field. */

export type Terms = {
  id: string;
  user_id: string;
  key_id: string;
  shops: string[];
  currency: "USD";
  per_order_cents: number;
  total_cents: number;
  expires_at: number;
};

export const SHOP_ID = "demo-shop";
export const MAX_CENTS = 100_000_000; // $1,000,000, the most the Guard accepts

/** "$250,000" or "4800.50" as cents. Null for anything that is not plainly an amount. */
export function cents(text: string): number | null {
  const match = /^\$?(\d{1,3}(?:,\d{3})*|\d+)(?:\.(\d{1,2}))?$/.exec(text.trim());
  if (!match) return null;
  const amount = Number(match[1].replaceAll(",", "")) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  return amount > 0 && amount <= MAX_CENTS ? amount : null;
}

export const dollars = (amount: number) =>
  `$${(amount / 100).toLocaleString("en-US", {
    minimumFractionDigits: amount % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  })}`;

export const mandateMessage = (payload: string) => `agentpay:mandate:v1:${payload}`;

export const enrolmentMessage = (userId: string, publicKey: string) =>
  `agentpay:enrol-key:v1:${userId}:${publicKey}`;

export const base64 = (bytes: ArrayBuffer) => btoa(String.fromCharCode(...new Uint8Array(bytes)));

export function mandateId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `mnd_${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}
