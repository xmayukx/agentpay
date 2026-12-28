"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { call } from "@/lib/client";

export default function Account() {
  const path = usePathname();
  const [email, setEmail] = useState<string | null>(null);

  useEffect(() => {
    call<{ email: string }>("/api/guard/me").then(
      (me) => setEmail(me.email),
      () => setEmail(null),
    );
  }, [path]);

  if (!email) {
    return (
      <Link className="btn line small" href="/signin">
        Sign in
      </Link>
    );
  }
  return (
    <button
      className="btn line small"
      title={email}
      onClick={async () => {
        await call("/api/session", "DELETE");
        window.location.assign("/");
      }}
    >
      Sign out
    </button>
  );
}
