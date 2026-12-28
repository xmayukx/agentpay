import "server-only";

export type Product = {
  id: string;
  name: string;
  description: string;
  price_cents: number;
  category: string;
};

const SHOP_URL = process.env.SHOP_URL ?? "http://localhost:8100";

/** The catalogue, dearest first, or null when the shop cannot be reached. */
export async function products(): Promise<Product[] | null> {
  try {
    const reply = await fetch(`${SHOP_URL}/products?limit=50`, {
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (!reply.ok) return null;
    const list = (await reply.json()) as Product[];
    return list.reverse();
  } catch {
    return null;
  }
}

export const dollars = (cents: number) =>
  `$${(cents / 100).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;

/** What the house rules refuse an agent. The Guard decides; this only says so in advance. */
export const restricted = (category: string) => category === "Fighter jets" || category === "Missiles";
