import { useEffect, useSyncExternalStore } from "react";
import { Languages } from "lucide-react";
import { language, setLanguage, isLanguage, subscribeLanguage, uiLanguages } from "./i18n";
import "./LanguagePicker.css";

export function useUiLanguage() {
  const locale = useSyncExternalStore(subscribeLanguage, language);
  useEffect(() => {
    const update = (value: unknown) => { if (isLanguage(value)) setLanguage(value, true); };
    const handleStorage = (e: StorageEvent) => { if (e.key === "jikimao.uiLanguage.v1") update(e.newValue); };
    window.addEventListener("storage", handleStorage);
    const unsubscribe = window.petApi?.onUiLanguage?.(update);
    return () => { window.removeEventListener("storage", handleStorage); unsubscribe?.(); };
  }, []);
  useEffect(() => {
    document.documentElement.lang = locale === "zh" ? "zh-CN" : locale;
    document.title = { zh: "极其猫", en: "Gemini-chan", ja: "とてもねこ", ko: "Gemini-chan" }[locale];
  }, [locale]);
  return locale;
}

const labels = { zh: "界面语言", en: "Interface language", ja: "表示言語", ko: "화면 언어" };
export function LanguagePicker({ compact = false }: { compact?: boolean }) {
  const locale = useSyncExternalStore(subscribeLanguage, language);
  return <label className={"ui-language" + (compact ? " compact" : "")} title={labels[locale]}>
    <Languages size={16} aria-hidden="true" />
    {!compact && <span>{labels[locale]}</span>}
    <select data-ui-language aria-label={labels[locale]} value={locale}
      onChange={e => { if (isLanguage(e.target.value)) setLanguage(e.target.value); }}>
      {Object.entries(uiLanguages).map(([id, name]) =>
        <option lang={id} value={id} key={id}>{name}</option>)}
    </select>
  </label>;
}
