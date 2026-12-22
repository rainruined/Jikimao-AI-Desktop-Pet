import toolNotices from "./locales/toolNotices";
import floating from "./locales/floating";
import welcome from "./locales/welcome";
import panel from "./locales/panel";
import studio from "./locales/studio";
import voices from "./locales/voices";
import connect from "./locales/connect";
import shell from "./locales/shell";
import companion from "./locales/companion";
import desk from "./locales/desk";

export const uiLanguages = { zh: "简体中文", en: "English", ja: "日本語", ko: "한국어" } as const;
export type UiLanguage = keyof typeof uiLanguages;
type Messages = Record<string, [string, string, string]>;
const messages: Messages = { ...toolNotices, ...floating, ...welcome, ...studio, ...connect, ...voices, ...panel, ...shell, ...companion, ...desk };
const position = { en: 0, ja: 1, ko: 2 } as const;
const key = "jikimao.uiLanguage.v1";

export function isLanguage(value: unknown): value is UiLanguage {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(uiLanguages, value);
}
export function detectLanguage(code?: string): UiLanguage {
  const base = code?.split(/[-_]/, 1)[0].toLowerCase();
  return isLanguage(base) ? base : "en";
}
function initial(): UiLanguage {
  // The tray may have changed the preference while the renderer was loading.
  if (typeof window !== "undefined" && isLanguage(window.petApi?.uiLanguage)) return window.petApi.uiLanguage;
  try {
    const saved = window.localStorage.getItem(key);
    if (isLanguage(saved)) return saved;
  } catch { /* read-only browser profile */ }
  return typeof navigator === "undefined" || !navigator.language ? "zh" : detectLanguage(navigator.language);
}
let active = initial();
const listeners = new Set<() => void>();
export const language = () => active;
// Resolve the built-in name at render time. Never translate user names or store a localized alias.
export function roleDisplayName(id: string | undefined, name: string) {
  return active === "zh" && id === "jikimao_001" && name === "jikimao" ? "极其猫" : name;
}
export function subscribeLanguage(notify: () => void) {
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}

export function setLanguage(locale: UiLanguage, native = false) {
  if (!isLanguage(locale)) return;
  try { window.localStorage.setItem(key, locale); } catch { /* session only */ }
  if (locale === active) return;
  active = locale;
  if (!native) window.petApi?.setUiLanguage?.(locale);
  for (const notify of listeners) notify();
}

// Use only for interface strings. Never pass in user conversations or notes.
export function translate(locale: UiLanguage, original: string, ...values: (string | number)[]) {
  const template = locale === "zh" || !Object.hasOwn(messages, original)
    ? original : messages[original][position[locale]] || original;
  return values.length ? template.replace(/\{(\d+)\}/g, (whole, n) => String(values[Number(n)] ?? whole)) : template;
}
export function t(original: string, ...values: (string | number)[]) {
  return translate(active, original, ...values);
}
