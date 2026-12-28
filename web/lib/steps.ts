/** What the chat server streams, and what the panel shows for it. */
import { dollars } from "./terms.ts";

export type Step =
  | { type: "text"; text: string }
  | { type: "tool_call"; name: string; input: Record<string, unknown> }
  | { type: "tool_result"; name: string; ok: boolean; output: string }
  | { type: "done"; reason: string }
  | { type: "error"; message: string }
  | { type: "restarted" };

/** The whole events in what has arrived so far, and the unfinished rest. */
export function events(buffer: string): { steps: Step[]; rest: string } {
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  const steps = parts.filter((p) => p.startsWith("data: ")).map((p) => JSON.parse(p.slice(6)) as Step);
  return { steps, rest };
}

export function doing(name: string, input: Record<string, unknown>): string {
  if (name === "search_products") {
    return input.query ? `Searching the catalogue for “${input.query}”` : "Looking through the catalogue";
  }
  if (name === "add_to_cart") return `Adding ${input.quantity ?? 1} × ${input.product_id} to a cart`;
  if (name === "request_checkout") return "Asking the Guard to check out";
  return name;
}

/** The raw error is written for the model; this is what the person is told. */
export function failed(name: string): string {
  if (name === "search_products") return "The search did not work.";
  if (name === "add_to_cart") return "That could not be added to the cart.";
  if (name === "request_checkout") {
    return "Checkout gave no clear answer. Ask the assistant what happened before trying again.";
  }
  return "A step did not work.";
}

export type Receipt = { label: string; tone: "ok" | "wait" | "no"; total: string; reasons: string[]; order: string };

const STATES: Record<string, [string, Receipt["tone"]]> = {
  paid: ["Paid (test money)", "ok"],
  reserved: ["Approved, payment still going through", "wait"],
  approval_needed: ["Needs your approval", "wait"],
  refused: ["Refused", "no"],
  rejected: ["You rejected this", "no"],
  failed: ["Payment failed", "no"],
};

/** The Guard's answer to a checkout. Built from its fields, never from the model's words. */
export function receipt(output: string): Receipt | null {
  try {
    const data = JSON.parse(output);
    const state = STATES[data.state];
    if (!state) return null;
    return {
      label: state[0],
      tone: state[1],
      total: typeof data.total_cents === "number" ? dollars(data.total_cents) : "",
      reasons: Array.isArray(data.reasons) ? data.reasons.map(String) : [],
      order: typeof data.order_id === "string" ? data.order_id : "",
    };
  } catch {
    return null;
  }
}
