import type { LLMConfigInfo } from "../types/pet";

// A profile may be renamed, change provider, or share a costume. None of those
// should transfer the user's visual preference to a different companion.
export const palettes = [
  { id: "iris", label: "星紫" },
  { id: "garnet", label: "绯月" },
  { id: "lagoon", label: "青瓷" },
  { id: "azure", label: "晴海" },
  { id: "amber", label: "杏茶" },
] as const;
export type Palette = typeof palettes[number]["id"];
export type ThemeChoice = Palette | "auto";
const preference = (id: string) => "jikimao.theme.v1." + id;

export function automaticTheme(id: string): Palette {
  if (!id || id === "jikimao" || id === "jikimao_001") return "iris";
  if (id === "grokchan") return "garnet";
  // Stable across launches, including the portable version's changing port.
  let value = 0;
  for (const letter of id) value = (Math.imul(value, 31) + letter.charCodeAt(0)) >>> 0;
  return palettes[1 + value % (palettes.length - 1)].id;
}

export function storedTheme(id: string): ThemeChoice {
  if (!id) return "auto";
  try {
    const choice = window.localStorage.getItem(preference(id));
    return palettes.find(p => p.id === choice)?.id ?? "auto";
  } catch { return "auto"; }
}

export function saveTheme(id: string, choice: ThemeChoice) {
  if (!id) return false;
  try {
    if (choice === "auto") window.localStorage.removeItem(preference(id));
    else window.localStorage.setItem(preference(id), choice);
    return true;
  } catch { return false; }
}

// Every surface that belongs to a character reads its colour from here: the
// console, her card in the switcher, the studio and the desktop bubble. There
// is no second copy to fall out of step. A choice still applies for this
// session when the browser profile cannot be written.
const session = new Map<string, ThemeChoice>();
const listeners = new Set<() => void>();
export const themeChoice = (id: string): ThemeChoice => session.get(id) ?? storedTheme(id);
export function paletteFor(id: string): Palette {
  const choice = themeChoice(id);
  return choice === "auto" ? automaticTheme(id) : choice;
}
export function chooseTheme(id: string, choice: ThemeChoice) {
  if (!id) return false;
  session.set(id, choice);
  const saved = saveTheme(id, choice);
  for (const notify of listeners) notify();
  return saved;
}
export function forgetTheme(id: string) {
  session.delete(id);
  saveTheme(id, "auto");
}
export function subscribeThemes(notify: () => void) {
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}

// A character being written has no id yet. Offer a colour nobody else wears,
// and save exactly the one that was on screen.
export function spareTheme(ids: string[]): Palette {
  const worn = new Set(ids.map(paletteFor));
  return palettes.find(p => !worn.has(p.id))?.id ?? palettes[ids.length % palettes.length].id;
}

// Before the socket says hello the console still belongs to somebody. Keep the
// last desktop character so neither launch nor a reconnect flashes a stranger's colours.
export interface KnownRole { id: string; name: string }
const lastRole = "jikimao.lastRole.v1";
export function rememberRole(role: KnownRole) {
  if (!role.id) return;
  try { window.localStorage.setItem(lastRole, JSON.stringify({ id: role.id, name: role.name })); } catch { /* session only */ }
}
export function rememberedRole(): KnownRole | undefined {
  try {
    const role = JSON.parse(window.localStorage.getItem(lastRole) || "null");
    return typeof role?.id === "string" && role.id && typeof role.name === "string" ? { id: role.id, name: role.name } : undefined;
  } catch { return undefined; }
}

export type ChatState = "pending" | "ready" | "missing" | "paused" | "invalid" | "unavailable";

// The socket only connects the renderer to the local server. A model name
// might be a placeholder, and a saved key does not prove remote availability.
export function chatState(config?: LLMConfigInfo): ChatState {
  if (!config) return "pending";
  if (config.invalid_connection) return "invalid";
  if (config.needs_proxy_ack) return "paused";
  if (config.needs_key || !config.model?.trim()) return "missing";
  return config.local_model || config.api_key_masked || config.needs_key === false ? "ready" : "missing";
}

export type CompanionRole = NonNullable<LLMConfigInfo["connection_roles"]>[number];

export function modelLabel(config: Pick<LLMConfigInfo, "model" | "grok_dual">) {
  return config.grok_dual ? "Grok 4.3 + 4.7" : config.model;
}
