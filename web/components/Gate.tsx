"use client";

import { useEffect, useRef } from "react";

const SEEN = "caliburn-seen-demo";

/** The warning every visitor meets first. */
export default function Gate() {
  const dialog = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    let seen: string | null = null;
    try {
      seen = localStorage.getItem(SEEN);
    } catch {}
    if (!seen && !dialog.current?.open) dialog.current?.showModal();
  }, []);

  const remember = () => {
    try {
      localStorage.setItem(SEEN, "1");
    } catch {}
  };

  return (
    <dialog ref={dialog} aria-labelledby="gate-title">
      <h2 id="gate-title">This store is fictional</h2>
      <ul>
        <li>It is a side project that demos AgentPay, a way to limit what an AI agent can spend.</li>
        <li>The company, the weapons, the aircraft and the prices are made up.</li>
        <li>Nothing is for sale, nothing is shipped and no money is taken, in rupees or any currency.</li>
        <li>Don’t enter real passwords, card numbers or personal details anywhere.</li>
      </ul>
      {/* remembered only when the button is pressed, not when Escape closes it */}
      <form method="dialog" onSubmit={remember}>
        <button className="btn wide">I understand it’s a demo</button>
      </form>
    </dialog>
  );
}
