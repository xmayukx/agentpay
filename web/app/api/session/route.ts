import { cookies } from "next/headers";
import { COOKIE, fromElsewhere, guard, jsonText, passOn, refuse } from "@/lib/server/guard";

/** Sign in. The token goes into a cookie that no script can read, never to the page. */
export async function POST(request: Request) {
  const foreign = fromElsewhere(request);
  if (foreign) return foreign;
  const body = await jsonText(request);
  if (body === null) return refuse(400, "Send JSON");
  const reply = await guard("/sessions", "POST", body);
  if (!reply.ok) return passOn(reply);
  const { token } = (await reply.json()) as { token: string };
  (await cookies()).set(COOKIE, token, {
    httpOnly: true,
    sameSite: "strict",
    path: "/",
    secure: request.headers.get("origin")?.startsWith("https:"),
  });
  return Response.json({ signed_in: true }, { status: 201 });
}

export async function DELETE(request: Request) {
  const foreign = fromElsewhere(request);
  if (foreign) return foreign;
  const reply = await guard("/sessions/current", "DELETE");
  // 401: already over. Anything else means the token still works, so keep saying signed in.
  if (!reply.ok && reply.status !== 401) {
    return refuse(502, "Could not sign out: the Guard did not answer. Try again.");
  }
  (await cookies()).delete(COOKIE);
  return new Response(null, { status: 204 });
}
