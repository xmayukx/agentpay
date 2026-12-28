"use client";

import { FormEvent, useState } from "react";
import { call } from "@/lib/client";

export default function SignIn() {
  const [creating, setCreating] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const who = { email: String(form.get("email")), password: String(form.get("password")) };
    setBusy(true);
    setProblem("");
    try {
      if (creating) {
        await call("/api/guard/users", "POST", who);
        setCreating(false); // the account exists now, so a retry only signs in
      }
      await call("/api/session", "POST", who);
      window.location.assign("/limit");
    } catch (error) {
      setProblem((error as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="wrap page narrow">
      <h2>{creating ? "Create a demo account" : "Sign in"}</h2>
      <p className="note">
        This is a demo. Use a made-up email and a password you use nowhere else.
      </p>
      <form onSubmit={submit}>
        <label htmlFor="email">Email</label>
        <input id="email" name="email" type="email" required placeholder="demo@example.com" />
        <label htmlFor="password">Password, 12 characters or more</label>
        <input id="password" name="password" type="password" required minLength={12} maxLength={128}
          autoComplete={creating ? "new-password" : "current-password"} />
        {problem && <p className="problem" role="alert">{problem}</p>}
        <button className="btn wide gap" disabled={busy}>
          {creating ? "Create account" : "Sign in"}
        </button>
      </form>
      <button className="btn line wide" onClick={() => { setCreating(!creating); setProblem(""); }}>
        {creating ? "I already have an account" : "Create an account"}
      </button>
    </div>
  );
}
