import "server-only";
import { fromElsewhere, guard, jsonText, passOn, refuse } from "./guard";

const AGENT_URL = process.env.AGENT_URL ?? "http://localhost:8300";

/**
 * Sends the page's request to the chat server, with a ticket the Guard issues to the
 * signed-in user for their own limit. The page never sees the ticket.
 */
export async function toAssistant(request: Request, path: "/chat" | "/chat/reset") {
  const foreign = fromElsewhere(request);
  if (foreign) return foreign;
  const text = await jsonText(request);
  const body = text === null ? null : (JSON.parse(text) as { mandate_id?: unknown; message?: unknown });
  const mandate = body?.mandate_id;
  if (typeof mandate !== "string" || !/^mnd_[0-9a-f]{32}$/.test(mandate)) {
    return refuse(400, "Choose a spending limit");
  }
  const issued = await guard(`/mandates/${mandate}/chat-ticket`, "POST");
  if (!issued.ok) return passOn(issued);
  const { ticket } = (await issued.json()) as { ticket: string };
  let reply: Response;
  // A limit on the wait for an answer to start, not on how long the steps then take.
  const waiting = new AbortController();
  const timer = setTimeout(() => waiting.abort(), 30_000);
  try {
    reply = await fetch(`${AGENT_URL}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(path === "/chat" ? { ticket, message: body?.message } : { ticket }),
      cache: "no-store",
      redirect: "error",
      signal: waiting.signal,
    });
  } catch {
    return refuse(502, "The assistant is not running. Start it, then try again.");
  } finally {
    clearTimeout(timer);
  }
  // A refused ticket means the two services hold different keys, not that the user is signed out.
  if (reply.status === 401) return refuse(502, "The assistant did not accept the Guard’s ticket");
  if (path === "/chat/reset" || !reply.ok) return passOn(reply);
  return new Response(reply.body, {
    headers: {
      "content-type": "text/event-stream",
      "cache-control": "no-store, no-transform", // compressing would hold the steps back
      "x-accel-buffering": "no",
    },
  });
}
