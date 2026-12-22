import type { ChatMessageItem, Live2DModelInfo } from "../types/pet";
import { emotionLabels } from "./studio";

type Model = Pick<Live2DModelInfo, "emotionMap"> | null | undefined;

// History can contain a previous outfit's markers, including the Grok set.
const builtIns = [
  ...Object.keys(emotionLabels), "smile", "smirk", "disgust", "fear", "star", "wink_r", "wink_l", "cheek",
  "skeptical", "giggle", "shy", "stunned", "embarrassed", "awakened", "queen",
  "happy", "angry", "sad", "surprised", "shocked", "laughing", "wink", "cry", "crying",
  "curious", "confused", "thinking", "grin", "pout", "proud", "tired", "annoyed",
];
const reserved = new Set((
  "英 英文 英语 英語 日 日本語 日语 日文 中 中文 中国語 韩 韓 韩语 韩文 한국어 " +
  "en english ja jp japanese zh zh-cn chinese ko kr korean think thinking_internal analysis tool system assistant user silent"
).split(" "));
const normalize = (word: string) => word.normalize("NFKC").trim().toLowerCase();

// Consume literal URLs and code before looking for square-bracket controls.
const token = /`[^`]*`|(?:https?:\/\/|www\.)\S+|!?\[[^\]\r\n]{0,256}\]\([^\r\n)]*\)|([\[［【])([^\[\]［］【】\r\n]{1,96})([\]］】])/giu;
const pairs = new Map([["[", "]"], ["［", "］"], ["【", "】"]]);

function cleanLine(line: string, names: Set<string>): string {
  let result = "", cursor = 0;
  for (const match of line.matchAll(token)) {
    const [, open, body, close] = match;
    if (!open || pairs.get(open) !== close) continue;
    const key = normalize(body).replace(/^(?:(?:emotion|expression|表情)\s*)?:\s*/, "");
    if (!names.has(key)) continue;
    let start = match.index!, end = start + match[0].length;
    // Also consume balanced wrappers such as 【[smirk]】 without eating normal parentheses.
    while (start > cursor && end < line.length) {
      let left = start - 1, right = end;
      while (left >= cursor && /\s/.test(line[left])) left--;
      while (right < line.length && /\s/.test(line[right])) right++;
      if (left < cursor || right >= line.length || pairs.get(line[left]) !== line[right]) break;
      start = left;
      end = right + 1;
    }
    for (let n = 0; n < 2 && line[start - 1] === "*" && line[end] === "*"; n++) {
      start--;
      end++;
    }
    if (line[start - 1] === "\\" || line[end] === "(" || /^:\s*https?:\/\//i.test(line.slice(end))) continue;
    result += line.slice(cursor, start);
    if (/^\s*[:：]?\s*$/.test(result)) result = "";
    if (!result || /\s$/.test(result)) {
      while (end < line.length && /\s/.test(line[end])) end++;
    }
    if (end === line.length || /^[,.;!?，。！？、]/.test(line[end])) result = result.trimEnd();
    cursor = end;
  }
  return cursor ? result + line.slice(cursor) : line;
}

export function expressionText(text: string, ...models: Model[]): string {
  if (!/[\[［【]/.test(text)) return text;
  const names = new Set(builtIns);
  for (const model of models) {
    for (const name of Object.keys(model?.emotionMap ?? {})) {
      const key = normalize(name);
      if (key && !reserved.has(key)) names.add(key);
    }
  }
  let fenced = false;
  return text.split(/\r?\n/).flatMap(line => {
    if (/^\s*```/.test(line)) {
      fenced = !fenced;
      return [line];
    }
    const clean = fenced ? line : cleanLine(line, names);
    return clean || clean === line ? [clean] : [];
  }).join(text.includes("\r\n") ? "\r\n" : "\n");
}

export function displayHistory(items: ChatMessageItem[], ...models: Model[]): ChatMessageItem[] {
  return items.flatMap(item => {
    if (item.role !== "ai") return [item];
    const content = expressionText(item.content, ...models);
    return content.trim() ? [{ ...item, content }] : [];
  });
}
