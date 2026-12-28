/** The calls a page may make of the Guard. Anything not listed here does not exist. */
const CALLS: Record<"GET" | "POST", RegExp[]> = {
  GET: [/^me$/, /^keys$/, /^mandates$/, /^orders$/, /^approvals$/, /^audit$/],
  POST: [
    /^users$/,
    /^keys$/,
    /^keys\/key_[0-9a-f]{24}\/revoke$/,
    /^mandates$/,
    /^mandates\/mnd_[0-9a-f]{32}\/revoke$/,
    /^approvals\/cart_[0-9a-f]{24}$/,
    /^approvals\/cart_[0-9a-f]{24}\/reject$/,
  ],
};

export const allowed = (method: "GET" | "POST", path: string) =>
  CALLS[method].some((call) => call.test(path));

/** The only query a page may pass on: which part of a long list it wants. */
export function paging(query: URLSearchParams): string {
  const kept = new URLSearchParams();
  for (const name of ["limit", "offset"]) {
    const value = query.get(name);
    if (value !== null && /^\d{1,9}$/.test(value)) kept.set(name, value);
  }
  return kept.size ? `?${kept}` : "";
}
