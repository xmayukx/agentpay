/** Calls from the page to the web app's own routes. */
export async function call<T>(url: string, method = "GET", body?: unknown): Promise<T> {
  const reply = await fetch(url, {
    method,
    headers: body === undefined ? undefined : { "content-type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  if (reply.status === 204) return undefined as T;
  const data = await reply.json().catch(() => null);
  if (!reply.ok) throw new Refusal(reply.status, explain(data?.detail));
  return data as T;
}

export class Refusal extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function explain(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((e) => `${e.loc?.at(-1) ?? "input"}: ${e.msg}`).join(". ");
  }
  return "That did not work. Try again.";
}

/**
 * Every item of a list the Guard hands out a page at a time, newest first. Items can move
 * between pages while we read, so each is kept once. `enough` stops early.
 */
export async function all<T>(
  url: string,
  key: (item: T) => string | number,
  enough: (page: T[]) => boolean = () => false,
): Promise<T[]> {
  const found = new Map<string | number, T>();
  for (let offset = 0; ; offset += 100) {
    const page = await call<T[]>(`${url}?limit=100&offset=${offset}`);
    for (const item of page) found.set(key(item), item);
    if (page.length < 100 || enough(page)) return [...found.values()];
  }
}
