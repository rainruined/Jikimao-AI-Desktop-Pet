import type { ChatMessageItem } from "../types/pet";
import type { ToolNotice } from "./toolFeedback";

export interface ChatEntry {
  id: number;
  at: number;
  role: "human" | "ai";
  // One item per spoken sentence. A human entry has exactly one.
  lines: string[];
  images: string[];
  // Heard through the microphone. "other" was not the owner's voice.
  voice?: "owner" | "other";
  // Set only for the response following a locally typed message.
  replyTo?: number;
  state: "waiting" | "talking" | "done" | "stopped" | "failed";
  notice?: ToolNotice;
}
const none: ChatEntry[] = [];
const limit = 300;
const otherVoice = /^（别人的声音）\s*/;

// Everything said since this window met a character. The server keeps the
// lasting history, but only after a turn is over, and never the offline
// replies or the progress of a tool. Both together make one conversation.
export class ChatLog {
  private talks = new Map<string, { since: number; entries: ChatEntry[] }>();
  private role = "";
  private count = 0;
  private pendingText?: number;
  private listeners = new Set<() => void>();

  subscribe = (notify: () => void) => {
    this.listeners.add(notify);
    return () => { this.listeners.delete(notify); };
  };
  entries(role: string): ChatEntry[] { return this.talks.get(role)?.entries ?? none; }
  since(role: string): number { return this.talks.get(role)?.since ?? Infinity; }

  enter(role: string) {
    if (role !== this.role) this.stop();
    this.role = role;
    if (role && !this.talks.has(role)) this.talks.set(role, { since: Date.now(), entries: none });
  }

  private write(change: (entries: ChatEntry[]) => ChatEntry[]) {
    const talk = this.talks.get(this.role);
    if (!talk) return;
    const next = change(talk.entries);
    if (next === talk.entries) return;
    talk.entries = next.length > limit ? next.slice(-limit) : next;
    for (const notify of this.listeners) notify();
  }
  private entry(role: ChatEntry["role"], state: ChatEntry["state"], part: Partial<ChatEntry> = {}): ChatEntry {
    return { id: ++this.count, at: Date.now(), role, lines: [], images: [], state, ...part };
  }
  // Only the last reply can still be open. Everything else is settled.
  private turn(change: (open: ChatEntry) => ChatEntry | undefined, create = false) {
    this.write(entries => {
      const last = entries.at(-1);
      const open = last?.role === "ai" && (last.state === "waiting" || last.state === "talking") ? last : undefined;
      if (!open && !create) return entries;
      const next = change(open ?? this.entry("ai", "talking"));
      const rest = open ? entries.slice(0, -1) : entries;
      return next ? [...rest, next] : rest;
    });
  }

  say(text: string) {
    const line = text.trim();
    if (line) this.write(entries => {
      const message = this.entry("human", "done", { lines: [line] });
      this.pendingText = message.id;
      return [...entries, message];
    });
  }
  // The transcript of a spoken message can arrive after its turn has started,
  // so it goes in front of a reply that is still empty. A pause in the middle of
  // a sentence is sent again as one longer sentence and replaces the first half.
  hear(text: string) {
    this.pendingText = undefined;
    const voice = otherVoice.test(text) ? "other" as const : "owner" as const;
    const line = text.replace(otherVoice, "").trim();
    if (!line) return;
    this.write(entries => {
      const end = entries.at(-1);
      const tail = end?.state === "waiting" && !end.lines.length && !end.images.length ? [end] : [];
      const said = tail.length ? entries.slice(0, -1) : entries;
      const last = said.at(-1);
      const longer = last?.voice === voice && last.lines[0] !== line && line.startsWith(last.lines[0]);
      return longer ? [...said.slice(0, -1), { ...last, lines: [line] }, ...tail]
        : [...said, this.entry("human", "done", { lines: [line], voice }), ...tail];
    });
  }
  begin() {
    const replyTo = this.pendingText;
    this.finish();
    this.write(entries => [...entries, this.entry("ai", "waiting",
      replyTo !== undefined && entries.at(-1)?.id === replyTo ? { replyTo } : {})]);
  }
  // Retrying sends trusted keyboard input. Never promote microphone audio
  // (including a transcript arriving mid-turn) or reuse an earlier question.
  retryText(role: string, reply: ChatEntry) {
    if (role !== this.role || reply.state !== "failed" || reply.replyTo === undefined) return;
    const entries = this.entries(role);
    const question = entries.at(-2);
    if (reply === entries.at(-1) && question?.role === "human" && !question.voice && question.id === reply.replyTo)
      return question.lines[0];
  }
  line(text: string) {
    if (text.trim()) this.turn(open => ({ ...open, state: "talking", notice: undefined, lines: [...open.lines, text.trim()] }), true);
  }
  picture(url: string) {
    this.turn(open => ({ ...open, state: "talking", notice: undefined, images: [...open.images, url] }), true);
  }
  note(notice: ToolNotice) { this.turn(open => ({ ...open, notice })); }

  private settle(state: "done" | "stopped" | "failed") {
    this.pendingText = undefined;
    this.turn(open => {
      const notice = open.notice?.status === "running" ? undefined : open.notice;
      const empty = !open.lines.length && !open.images.length && !notice;
      return empty && state !== "failed" ? undefined : { ...open, state, notice };
    });
  }
  finish() { this.settle("done"); }
  stop() { this.settle("stopped"); }
  fail() { this.settle("failed"); }
}
export const chatLog = new ChatLog();

export function moment(stamp: unknown): number | undefined {
  if (typeof stamp !== "string" || !/^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/.test(stamp)) return undefined;
  const value = new Date(stamp).getTime();
  return Number.isNaN(value) ? undefined : value;
}
// The log already covers this session. Take only older messages from the
// server so nothing appears twice. Its clock is this computer's clock, in seconds.
export function earlier(history: ChatMessageItem[], since: number) {
  return history.filter(item => {
    const at = moment(item.timestamp);
    return at === undefined || at < Math.floor(since / 1000) * 1000;
  });
}

export interface Say { main: string; sub?: string }
export function spoken(line: string): Say {
  const [main = "", ...rest] = line.split(/\r?\n/).map(row => row.trim()).filter(Boolean);
  return rest.length ? { main, sub: rest.join(" ") } : { main };
}

function script(rows: string[]) {
  const text = rows.join("");
  return /[\u3040-\u30ff]/.test(text) ? "ja" : /[\uac00-\ud7af]/.test(text) ? "ko" : /[\u3400-\u9fff]/.test(text) ? "zh" : /[a-z]/i.test(text) ? "en" : "";
}
// Stored replies put a sentence and its translation on alternating rows. Pair
// them up again, in the order the speech bubble uses. Chinese first is only a
// display order: the default setting stores the Japanese line first.
export function sentences(text: string, chineseFirst = false): Say[] {
  const rows = text.split(/\r?\n/).map(row => row.trim());
  // A missing translation leaves an empty row. Only drop one that is left over.
  if (rows.length % 2 && !rows.at(-1)) rows.pop();
  const plain = rows.filter(Boolean).map(main => ({ main }));
  if (rows.length < 2 || rows.length % 2) return plain;
  const [first, second] = [0, 1].map(side => rows.filter((_, i) => i % 2 === side));
  const [a, b] = [script(first), script(second)];
  // Kanji alone may be Japanese, so a Japanese column can hold such rows. A
  // kana row in the other column means the rows do not alternate.
  const fits = (row: string, own: string) => ["", "en", own, ...(own === "ja" ? ["zh"] : [])].includes(script([row]));
  if (!a || !b || a === b || !first.every(row => fits(row, a)) || !second.every(row => fits(row, b))) return plain;
  const swap = chineseFirst && a === "ja" && b === "zh";
  return first.flatMap((row, i) => {
    const pair = (swap ? [second[i], row] : [row, second[i]]).filter(Boolean);
    return pair.length ? [pair[1] ? { main: pair[0], sub: pair[1] } : { main: pair[0] }] : [];
  });
}
