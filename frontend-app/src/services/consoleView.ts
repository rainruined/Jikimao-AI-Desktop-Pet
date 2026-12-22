import type { KnownRole, Palette } from "./companion";

export type ConsolePage = "home" | "studio" | "memory" | "watch" | "feed" | "voice" | "skins" | "settings";
// The first four belong to the character on the desktop. The last two belong
// to the person and this computer, and stay the same whoever is here.
export const herSections = ["model", "language", "companion", "tools"] as const;
export const sharedSections = ["owner", "audio"] as const;
export type SettingsSection = typeof herSections[number] | typeof sharedSections[number];
export type Jump = Exclude<ConsolePage, "settings"> | SettingsSection | "chat";

// One value decides which page is showing. It lives above the panel, so a
// change of character or a reconnect leaves the owner where they were.
// The conversation is the home page with room for words. The rail lists both, so
// each has a way in of its own.
export interface ConsoleView { page: ConsolePage; section: SettingsSection; chat: boolean }
export const firstView: ConsoleView = { page: "home", section: "model", chat: false };

const isSection = (id: Jump): id is SettingsSection => ([...herSections, ...sharedSections] as string[]).includes(id);
export function viewFor(id: Jump, from: ConsoleView = firstView): ConsoleView {
  if (id === "chat" || id === "home") return { ...from, page: "home", chat: id === "chat" };
  return isSection(id) ? { ...from, page: "settings", section: id } : { ...from, page: id };
}

// Whoever the console is about. That is always the character on the desktop,
// except while a new one is being written or a broken one repaired in the studio.
export interface Subject extends KnownRole { kind: "draft" | "away"; palette: Palette }
