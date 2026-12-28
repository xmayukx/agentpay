"use client";

import { ASK } from "./Assistant";

/** Opens the assistant with the request typed in. The user still presses Send. */
export default function AskToBuy({ name, small }: { name: string; small?: boolean }) {
  return (
    <button
      className={small ? "btn line small" : "btn"}
      onClick={() => window.dispatchEvent(new CustomEvent(ASK, { detail: `Buy one ${name}.` }))}
    >
      Ask to buy
    </button>
  );
}
