import "server-only";
import { cookies } from "next/headers";

const GUARD_URL = process.env.GUARD_URL ?? "http://localhost:8200";
export const COOKIE = "caliburn_session";

export const refuse = (status: number, detail: string) => Response.json({ detail }, { status });

/** Only our own pages may change anything: another site's request carries another Origin. */
export function fromElsewhere(request: Request): Response | null {
  const origin = request.headers.get("origin");
  const host = request.headers.get("host");
  if (!origin || !host || !URL.canParse(origin) || new URL(origin).host !== host) {
    return refuse(403, "This request did not come from the store");
  }
  return null;
}

/** The body as JSON text, or null when it is not JSON or is far too big. */
export async function jsonText(request: Request): Promise<string | null> {
  if (!request.headers.get("content-type")?.startsWith("application/json")) return null;
  const text = await request.text();
  if (text.length > 5000) return null;
  try {
    JSON.parse(text);
  } catch {
    return null;
  }
  return text;
}

/** Calls the Guard's user API, as the signed-in user when there is one. */
export async function guard(path: string, method: string, body?: string): Promise<Response> {
  const token = (await cookies()).get(COOKIE)?.value;
  const headers: Record<string, string> = {};
  if (token) headers.authorization = `Bearer ${token}`;
  if (body !== undefined) headers["content-type"] = "application/json";
  try {
    return await fetch(`${GUARD_URL}${path}`, {
      method,
      headers,
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(15000),
    });
  } catch {
    return refuse(502, "The Guard is not answering. Start it, then try again.");
  }
}

/** The Guard's answer, passed on as it is. */
export const passOn = (reply: Response) =>
  new Response(reply.status === 204 ? null : reply.body, {
    status: reply.status,
    headers: {
      "content-type": reply.headers.get("content-type") ?? "application/json",
      "cache-control": "no-store",
    },
  });
