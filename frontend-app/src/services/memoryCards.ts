export const tiers = ["core", "profile", "recent"] as const;
export type Tier = typeof tiers[number];
export interface Card { tier: Tier; text: string }
export interface Memories { cards: Card[]; truncated: boolean }
export class CardError extends Error {
  constructor(public readonly kind: "changed" | "invalid" | "conflict" | "unavailable") { super(kind); }
}

const isTier = (tier: unknown): tier is Tier => tiers.some(name => name === tier);

// Memory never goes through a text generation endpoint. The Electron session
// also limits this API to the running instance of the local desktop service.
async function request(base: string, role: string, signal: AbortSignal, card?: Card, archive = false) {
  const origin = new URL(base);
  if (!role || !["127.0.0.1", "[::1]", "localhost"].includes(origin.hostname) ||
      !["http:", "https:"].includes(origin.protocol) || origin.username || origin.password ||
      origin.search || origin.hash || origin.pathname !== "/") throw new CardError("unavailable");
  const url = new URL("/api/jkm/memory/cards" + (archive ? "/archive" : ""), origin);
  if (!card) url.searchParams.set("role_id", role);
  const response = await fetch(url.toString(), {
    signal, cache: "no-store", redirect: "error",
    ...(card && { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role_id: role, tier: card.tier, text: card.text }) }),
  });
  if (response.status === 409) {
    const reason = await response.json().catch(() => null);
    throw new CardError(reason?.detail === "card_conflict" ? "conflict" : "changed");
  }
  if (card && (response.status === 400 || response.status === 422)) throw new CardError("invalid");
  if (!response.ok) throw new CardError("unavailable");
  const data = await response.json();
  if (data?.role_id !== role) throw new CardError("changed");
  return data;
}

export async function readMemories(base: string, role: string, signal: AbortSignal): Promise<Memories> {
  const { cards, truncated } = await request(base, role, signal);
  if (!Array.isArray(cards) || cards.length > 300 || typeof truncated !== "boolean" ||
      !cards.every(row => isTier(row?.tier) && typeof row.text === "string" && row.text.trim() &&
        Array.from(row.text).length <= 360)) throw new CardError("unavailable");
  return { cards: cards.map(({tier, text}) => ({tier, text})), truncated };
}

export async function writeMemory(base: string, role: string, signal: AbortSignal, card: Card, archive = false) {
  if (!isTier(card.tier) || !card.text.trim() || Array.from(card.text).length > (archive ? 360 : 240) ||
      /[\r\n]/.test(card.text)) throw new CardError("invalid");
  const result = await request(base, role, signal, card, archive);
  const tier: unknown = result.tier;
  if (!isTier(tier) || (archive ? result.archived !== true || tier !== card.tier : typeof result.added !== "boolean")) {
    throw new CardError("unavailable");
  }
  return { tier, added: !archive && result.added === true };
}
