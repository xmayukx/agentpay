"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { call, Refusal } from "@/lib/client";
import { doing, events, failed, Receipt, receipt, Step } from "@/lib/steps";
import { dollars, Terms } from "@/lib/terms";

/** Any "Ask to buy" button says what it wants with this event. */
export const ASK = "caliburn-ask";

type Line =
  | { kind: "you" | "bot" | "step" | "problem"; text: string }
  | { kind: "receipt"; receipt: Receipt };
type Limit = { id: string; status: string; payload: string };
type Ready = "loading" | "signed-out" | "no-limit" | "ready";

export default function Assistant() {
  const [open, setOpen] = useState(false);
  const [ready, setReady] = useState<Ready>("loading");
  const [limits, setLimits] = useState<Limit[]>([]);
  const [chosen, setChosen] = useState("");
  // One transcript for each limit, as the chat server keeps one memory for each.
  const [chats, setChats] = useState<Record<string, Line[]>>({});
  const [loadProblem, setLoadProblem] = useState("");
  const lines = chats[chosen] ?? [];
  // Limits whose server memory has been cleared since this page loaded, to match the screen.
  const cleared = useRef(new Set<string>());
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const log = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    setLoadProblem("");
    try {
      const all = await call<Limit[]>("/api/guard/mandates?limit=100&offset=0");
      const active = all.filter((l) => l.status === "active");
      setLimits(active);
      setChosen((was) => (active.some((l) => l.id === was) ? was : (active[0]?.id ?? "")));
      setReady(active.length ? "ready" : "no-limit");
    } catch (error) {
      if (error instanceof Refusal && error.status === 401) {
        setReady("signed-out");
        setChats({}); // the next person at this screen does not get this chat
        cleared.current.clear();
      } else {
        setLoadProblem((error as Error).message);
      }
    }
  }, []);

  useEffect(() => {
    const ask = (event: Event) => {
      setOpen(true);
      setDraft((event as CustomEvent<string>).detail);
    };
    window.addEventListener(ASK, ask);
    return () => window.removeEventListener(ASK, ask);
  }, []);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [chats, chosen]);

  const change = (limit: string, edit: (lines: Line[]) => Line[]) =>
    setChats((all) => ({ ...all, [limit]: edit(all[limit] ?? []) }));
  const add = (line: Line) => change(chosen, (l) => [...l, line]);

  function show(step: Step) {
    if (step.type === "text") {
      change(chosen, (l) => {
        const last = l.at(-1);
        return last?.kind === "bot"
          ? [...l.slice(0, -1), { kind: "bot", text: last.text + step.text }]
          : [...l, { kind: "bot", text: step.text }];
      });
    } else if (step.type === "tool_call") {
      add({ kind: "step", text: doing(step.name, step.input) });
    } else if (step.type === "tool_result") {
      const answer = step.name === "request_checkout" && step.ok ? receipt(step.output) : null;
      if (answer) add({ kind: "receipt", receipt: answer });
      else if (!step.ok) add({ kind: "problem", text: failed(step.name) });
    } else if (step.type === "error") {
      add({ kind: "problem", text: step.message });
    } else if (step.type === "restarted") {
      add({ kind: "step", text: "The conversation was long, so the assistant started over" });
    } else if (step.reason !== "end_turn") {
      add({ kind: "problem", text: "The assistant stopped before finishing. Ask what happened before trying again." });
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault();
    const message = draft.trim();
    if (!message || busy) return;
    setBusy(true);
    setDraft("");
    const giveBack = () => setDraft((typed) => typed || message);
    try {
      if (!cleared.current.has(chosen)) {
        await call("/api/chat/reset", "POST", { mandate_id: chosen });
        cleared.current.add(chosen);
      }
    } catch (error) {
      add({ kind: "problem", text: (error as Error).message });
      giveBack();
      setBusy(false);
      await load();
      return;
    }
    add({ kind: "you", text: message });
    try {
      const reply = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ mandate_id: chosen, message }),
      });
      if (!reply.ok || !reply.body) {
        const detail = (await reply.json().catch(() => null))?.detail;
        add({ kind: "problem", text: typeof detail === "string" ? detail : "That did not work. Try again." });
        giveBack();
        await load(); // the sign-in or the limit may have ended
        return;
      }
      const reader = reply.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      let finished = false;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        const read = events(buffer + value);
        buffer = read.rest;
        for (const step of read.steps) {
          finished ||= step.type === "done" || step.type === "error";
          show(step);
        }
      }
      if (!finished) throw new Error("cut off");
    } catch {
      add({ kind: "problem", text: "The connection dropped. Anything already started still finishes." });
    } finally {
      setBusy(false);
    }
  }

  async function startOver() {
    try {
      await call("/api/chat/reset", "POST", { mandate_id: chosen });
      change(chosen, () => []);
    } catch (error) {
      add({ kind: "problem", text: (error as Error).message });
    }
  }

  if (!open) {
    return (
      <button className="btn fab" onClick={() => setOpen(true)}>
        Procurement assistant
      </button>
    );
  }

  return (
    <aside aria-label="Procurement assistant">
      <div className="ah">
        <div>
          <h3>Procurement assistant</h3>
          <span className="mut small-print">Demo only. Test money, nothing is delivered.</span>
        </div>
        <button onClick={() => setOpen(false)} aria-label="Close">
          ×
        </button>
      </div>
      <div id="log" ref={log} aria-live="polite">
        <div className="bot">
          Tell me what you need. I’ll find it and ask to check out. Your signed limit is checked
          before anything is paid.
        </div>
        {lines.map((line, i) =>
          line.kind === "receipt" ? (
            <div key={i} className="receipt">
              <div className="spread">
                <span className={`tag ${line.receipt.tone}`}>{line.receipt.label}</span>
                <span className="price">{line.receipt.total}</span>
              </div>
              {line.receipt.reasons.map((reason) => (
                <p key={reason} className="mut">{reason}</p>
              ))}
              {line.receipt.order && <p className="mut small-print">Order {line.receipt.order}</p>}
              <p>
                <Link
                  href={line.receipt.label === "Needs your approval" ? "/approvals" : "/orders"}
                  onClick={() => setOpen(false)}
                >
                  <u>{line.receipt.label === "Needs your approval" ? "Review it" : "See your orders"}</u>
                </Link>
              </p>
            </div>
          ) : (
            <div key={i} className={line.kind}>{line.text}</div>
          ),
        )}
        {busy && <div className="mut small-print">Working</div>}
      </div>
      {loadProblem && (
        <div className="ask">
          <p className="problem" role="alert">{loadProblem}</p>
          <button className="btn line small" onClick={load}>Try again</button>
        </div>
      )}
      {ready === "signed-out" && (
        <p className="ask">
          <Link className="btn wide" href="/signin" onClick={() => setOpen(false)}>Sign in to use it</Link>
        </p>
      )}
      {ready === "no-limit" && (
        <p className="ask">
          <Link className="btn wide" href="/limit" onClick={() => setOpen(false)}>Sign a spending limit first</Link>
        </p>
      )}
      {ready === "ready" && (
        <>
          <div className="chips">
            {["Buy one Wasp.", "Buy one Kestrel.", "Buy one Talon F1."].map((text) => (
              <button key={text} onClick={() => setDraft(text)}>{text.slice(0, -1)}</button>
            ))}
            <button onClick={startOver} disabled={busy}>New chat</button>
          </div>
          <div className="against">
            <label htmlFor="against">Spending against</label>
            <select id="against" value={chosen} onChange={(e) => setChosen(e.target.value)} disabled={busy}>
              {limits.map((limit) => {
                const terms = JSON.parse(limit.payload) as Terms;
                return (
                  <option key={limit.id} value={limit.id}>
                    {dollars(terms.per_order_cents)} an order, {dollars(terms.total_cents)} in all
                  </option>
                );
              })}
            </select>
          </div>
          <form className="ask" onSubmit={send}>
            <input value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={2000}
              placeholder="What do you need?" aria-label="Message" />
            <button className="btn" disabled={busy || !draft.trim()}>Send</button>
          </form>
        </>
      )}
    </aside>
  );
}
