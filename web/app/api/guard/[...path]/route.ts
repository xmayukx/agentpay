import { fromElsewhere, guard, jsonText, passOn, refuse } from "@/lib/server/guard";
import { allowed, paging } from "@/lib/allowed";

type Context = { params: Promise<{ path: string[] }> };

export async function GET(request: Request, { params }: Context) {
  const path = (await params).path.join("/");
  if (!allowed("GET", path)) return refuse(404, "No such call");
  return passOn(await guard(`/${path}${paging(new URL(request.url).searchParams)}`, "GET"));
}

export async function POST(request: Request, { params }: Context) {
  const foreign = fromElsewhere(request);
  if (foreign) return foreign;
  const path = (await params).path.join("/");
  if (!allowed("POST", path)) return refuse(404, "No such call");
  let body: string | undefined;
  if (!path.endsWith("/revoke") && !path.endsWith("/reject")) {
    const text = await jsonText(request);
    if (text === null) return refuse(400, "Send JSON");
    body = text;
  }
  return passOn(await guard(`/${path}`, "POST", body));
}
