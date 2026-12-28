/** The calls a page may make of the Guard. Anything not listed here does not exist. */
const CALLS: Record<"GET" | "POST", RegExp[]> = {
  GET: [/^me$/, /^keys$/, /^mandates$/],
  POST: [
    /^users$/,
    /^keys$/,
    /^keys\/key_[0-9a-f]{24}\/revoke$/,
    /^mandates$/,
    /^mandates\/mnd_[0-9a-f]{32}\/revoke$/,
  ],
};

export const allowed = (method: "GET" | "POST", path: string) =>
  CALLS[method].some((call) => call.test(path));
